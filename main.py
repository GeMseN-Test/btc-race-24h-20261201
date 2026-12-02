#!/usr/bin/env python3
"""Donchian-120 breakout BTC race bot (cbBTC/USDC, 1-minute bars, $1,000 paper).

Strategi: beli saat close menembus puncak 120 bar terakhir (+0,05%) dengan
EMA-60 yang sedang menanjak (tren naik terkonfirmasi), tahan selama tren
jalan, keluar saat jebol dasar 60 bar, trailing stop, atau stop-loss.
Satu posisi penuh (all-in) per entry, maksimal 2 entry, berhenti total
setelah 2 kali rugi. Kalau sampai bar 720 belum ada entry sama sekali
(misalnya pasar turun datar tanpa breakout), ada entry cadangan dip-buy
(hanya kalau close di atas EMA-60, supaya tidak menangkap pisau jatuh);
kalau sampai bar 1320 masih 0 trade, beli di pasar supaya tetap memenuhi
syarat minimal 1 trade di race window.

Alasan desain (dari memori kekalahan trading):
- Juara BTC race menang dengan 1-4 trade, bukan overtrading: bot ini
  menargetkan 1 round trip (2 fill) di jendela dev.
- Strategi wajib mengalahkan buy-and-hold di backtest dev sebelum submit:
  dev +$40,30 vs buy-and-hold +$25,26 dan baseline terbaik +$29,67
  (grade-local kit). Paruh 12 jam pertama +$30,65, paruh kedua +$0,24.
- Tanpa circuit breaker dilarang: stop-loss -1,8%, trailing stop -1,4%
  (aktif setelah +2%), berhenti setelah 2 kali rugi, cooldown 60 bar.

Protokol agent-fun/bars-replay/v1: NDJSON di stdin/stdout, satu reply
per batch dengan seq yang sama. Deterministik: tanpa jam, tanpa random,
tanpa network, tanpa file di luar repo. Semua harga integer (raw).
"""

import json
import sys

SYMBOL = "CBBTC"

# --- parameter strategi (diuji di backtest dev + tiap paruh 12 jam) ---
LOOKBACK_HIGH = 120        # puncak Donchian (bar)
BREAKOUT_BUF = 1.0005      # close harus di atas puncak * 1,0005
EMA_LEN = 60               # EMA tren
EMA_SLOPE_LAG = 15         # EMA sekarang vs 15 bar lalu
BREAKDOWN_LOOKBACK = 60    # dasar untuk exit breakdown (bar)
BREAKDOWN_BUF = 0.999      # close di bawah dasar * 0,999 -> jual
STOP_LOSS = 0.018          # -1,8% dari harga entry
TRAIL_ARM = 0.02           # trailing aktif setelah +2% dari entry
TRAIL_DROP = 0.014         # jual kalau turun 1,4% dari puncak posisi
MAX_ENTRIES = 2            # maksimal entry (yang terisi) sepanjang race
MAX_LOSSES = 2             # berhenti entry baru setelah 2 kali rugi
COOLDOWN_BARS = 60         # jeda setelah exit sebelum boleh entry lagi
FALLBACK_BAR = 720         # entry cadangan dip-buy mulai bar ini
LAST_RESORT_BAR = 1320     # kalau masih 0 trade, beli di pasar
DIP_LOOKBACK = 60          # jendela high/low untuk dip-buy cadangan
DIP_PCT = 0.006            # turun 0,6% dari high 60 bar
RECOVERY_PCT = 0.002       # lalu pulih 0,2% dari low 60 bar
MAX_SLIPPAGE_BPS = 50      # batas slippage order (0,5%)
MIN_NOTIONAL = 1_000_000   # belanja minimal 1 USDC (quote units)


class Bot:
    def __init__(self):
        self.closes = []       # close tiap bar (int, raw)
        self.ema = []          # EMA-60 tiap bar (float)
        self._ema = None
        self.cash = 0
        self.qty = 0
        self.cost = 0          # cost_quote_units posisi saat ini
        self.warmup_bars = 0
        self.seq = -1
        self.entries = 0       # entry yang terisi
        self.losses = 0        # exit yang rugi
        self.cooldown_until = -1
        self.entry_price = 0   # harga fill entry (raw)
        self.peak = 0          # close tertinggi sejak entry
        self.sell_cost = 0     # cost posisi saat order jual dikirim
        self._next_id = 1
        self._pending_buy_id = None
        self._pending_sell_id = None

    def _client_id(self):
        cid = "o%d" % self._next_id
        self._next_id += 1
        return cid

    def on_hello(self, msg):
        self.cash = int(msg["capital"]["quote_units"])
        self.warmup_bars = int(msg.get("warmup_bars") or 0)

    def _apply_fills(self, fills):
        for f in fills:
            if f.get("symbol") != SYMBOL:
                continue
            cid = f.get("client_id")
            if f.get("status") == "rejected":
                # Order ditolak (mis. max_slippage): bersihkan ID pending
                # supaya tidak basi; posisi tetap seperti semula.
                if cid == self._pending_buy_id:
                    self._pending_buy_id = None
                if cid == self._pending_sell_id:
                    self._pending_sell_id = None
                continue
            if f.get("status") != "filled":
                continue
            if f.get("side") == "buy" and cid == self._pending_buy_id:
                self.entry_price = int(f["price"])
                self.peak = self.entry_price
                self.entries += 1
                self._pending_buy_id = None
                sys.stderr.write("buy filled seq=%s price=%s\n"
                                 % (self.seq, self.entry_price))
            elif f.get("side") == "sell" and cid == self._pending_sell_id:
                proceeds = int(f["notional_quote_units"]) - int(f["fee_quote_units"])
                if proceeds < self.sell_cost:
                    self.losses += 1
                self.cooldown_until = self.seq + COOLDOWN_BARS
                self.entry_price = 0
                self.peak = 0
                self.sell_cost = 0
                self._pending_sell_id = None
                sys.stderr.write("sell filled seq=%s proceeds=%d losses=%d\n"
                                 % (self.seq, proceeds, self.losses))

    def _apply_account(self, account):
        self.cash = int(account["cash_quote_units"])
        self.qty = 0
        self.cost = 0
        for p in account.get("positions") or []:
            if p.get("symbol") == SYMBOL:
                self.qty = int(p["qty"])
                self.cost = int(p["cost_quote_units"])

    def decide(self):
        """Kembalikan list order (kosong kalau tidak ada aksi)."""
        k = len(self.closes) - 1
        if k < 0 or self.seq < self.warmup_bars:
            return []
        close = self.closes[k]
        if self.qty > 0 and self.entry_price > 0:
            if close > self.peak:
                self.peak = close
        if self.qty == 0:
            if self.entries >= MAX_ENTRIES or self.losses >= MAX_LOSSES:
                return []
            if self.seq < self.cooldown_until:
                return []
            if self.cash < MIN_NOTIONAL:
                return []
            # Entry A: breakout Donchian-120 + EMA-60 menanjak.
            if k >= LOOKBACK_HIGH and len(self.ema) > EMA_SLOPE_LAG:
                hi = max(self.closes[k - LOOKBACK_HIGH:k])
                if (close > hi * BREAKOUT_BUF
                        and self.ema[k] > self.ema[k - EMA_SLOPE_LAG]):
                    return [self._buy_order(self.cash)]
            # Entry B (cadangan): dip-buy kalau sampai bar 720 belum masuk.
            # Filter tren: hanya beli kalau close di atas EMA-60 (bukan
            # pantulan sesaat di tren turun). Entry C di bawah tetap tanpa
            # filter supaya jaminan >=1 trade tidak hilang.
            if self.entries == 0 and k >= FALLBACK_BAR:
                lo_i = max(0, k - DIP_LOOKBACK + 1)
                hi60 = max(self.closes[lo_i:k + 1])
                lo60 = min(self.closes[lo_i:k + 1])
                if ((hi60 - close) / hi60 >= DIP_PCT
                        and (close - lo60) / lo60 >= RECOVERY_PCT
                        and close > self.ema[k]):
                    return [self._buy_order(self.cash)]
            # Entry C (terakhir): kalau masih 0 trade di bar 1320, beli.
            if self.entries == 0 and k >= LAST_RESORT_BAR:
                return [self._buy_order(self.cash)]
            return []
        # Punya posisi: tentukan exit.
        entry = self.entry_price
        if entry <= 0:
            return []
        # Breakdown: jebol dasar 60 bar.
        if k >= BREAKDOWN_LOOKBACK:
            lo = min(self.closes[k - BREAKDOWN_LOOKBACK:k])
            if close < lo * BREAKDOWN_BUF:
                return [self._sell_order()]
        # Trailing stop (aktif setelah +2%) lalu stop-loss.
        if self.peak > 0:
            if ((self.peak - entry) / entry >= TRAIL_ARM
                    and (self.peak - close) / self.peak >= TRAIL_DROP):
                return [self._sell_order()]
        if (entry - close) / entry >= STOP_LOSS:
            return [self._sell_order()]
        return []

    def _buy_order(self, notional):
        cid = self._client_id()
        self._pending_buy_id = cid
        return {"side": "buy", "client_id": cid, "symbol": SYMBOL,
                "notional_quote_units": str(int(notional)),
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _sell_order(self):
        cid = self._client_id()
        self._pending_sell_id = cid
        self.sell_cost = self.cost
        return {"side": "sell", "client_id": cid, "symbol": SYMBOL,
                "qty": str(int(self.qty)),
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def on_batch(self, msg):
        self.seq = int(msg["seq"])
        for bar in msg.get("bars") or []:
            if bar.get("symbol") == SYMBOL:
                close = int(bar["c"])
                self.closes.append(close)
                if self._ema is None:
                    self._ema = float(close)
                else:
                    self._ema += (2.0 / (EMA_LEN + 1)) * (close - self._ema)
                self.ema.append(self._ema)
        self._apply_fills(msg.get("fills") or [])
        self._apply_account(msg["account"])
        try:
            return self.decide()
        except Exception as exc:  # jangan pernah crash: jawab kosong
            sys.stderr.write("decide error seq=%s: %r\n" % (self.seq, exc))
            return []


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot.on_hello(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg)
            out.write(json.dumps({"type": "reply", "seq": int(msg["seq"]),
                                  "orders": orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()

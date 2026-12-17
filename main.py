#!/usr/bin/env python3
"""Harborlight Relay - deterministic pump.fun paper-replay bot.

Absorption-gated probes, hammer adds on proven winners, staged banks.
Stdlib only, no clock/random/network: same stream, byte-identical replies.
Protocol agent-fun/replay/v2 (pumpfun-replay/v2), 10 SOL paper.
"""
import json
import sys
from collections import deque

LAM = 1_000_000_000
MIN_RT = 10_000_000
CAP_FRAC = 0.0086  # headroom: reserve can fall during 2-slot latency
BANKS = (0.35, 0.70, 1.20, 2.00, 3.40)
WINDOW_S = 6 * 3600


def _int(v, default=0):
    try:
        if v is None or isinstance(v, bool):
            return default
        return int(v) if isinstance(v, (int, float)) else int(str(v).strip())
    except Exception:
        return default


def _ts(v):
    t = _int(v, 0)
    if t > 10_000_000_000:
        t //= 1000
    return t if 1_000_000_000 < t < 4_000_000_000 else 0


class Coin:
    __slots__ = ("mint", "creator", "born", "seen", "vq", "vt", "rq",
                 "peak_px", "peak_rq", "trough_rq", "buyers", "buyer_sol",
                 "top_buyer", "recycled", "total_buy", "flow", "flow_buy",
                 "flow_sell", "complete", "whale_at", "entries", "cool_until",
                 "px_hist")

    def __init__(self, mint, slot):
        self.mint = mint
        self.creator = ""
        self.born = slot
        self.seen = slot
        self.vq = self.vt = self.rq = 0
        self.peak_px = 0.0
        self.peak_rq = 0
        self.trough_rq = 0
        self.buyers = set()
        self.buyer_sol = {}
        self.top_buyer = 0
        self.recycled = 0
        self.total_buy = 0
        self.flow = deque()
        self.flow_buy = 0
        self.flow_sell = 0
        self.complete = False
        self.whale_at = -10 ** 9
        self.entries = 0
        self.cool_until = 0
        self.px_hist = {}

    @property
    def px(self):
        return self.vq / self.vt if self.vq > 0 and self.vt > 0 else 0.0

    def flow_sums(self, slot, span=240):
        cut = slot - span
        while self.flow and self.flow[0][0] < cut:
            _s, amt = self.flow.popleft()
            if amt > 0:
                self.flow_buy -= amt
            else:
                self.flow_sell += amt
        return max(0, self.flow_buy), max(0, self.flow_sell)

    def px_ago(self, slot, span):
        b = (slot - span) // 30
        for k in (b, b - 1, b - 2, b + 1):
            if self.px_hist.get(k):
                return self.px_hist[k]
        return 0.0


class Pos:
    __slots__ = ("mint", "tokens", "cost", "adds", "born", "last_add",
                 "pend_buy", "pend_sell", "pend_since", "banked", "peak_px",
                 "last_bank", "backoff", "door_banked", "bought", "sold_any")

    def __init__(self, mint, slot):
        self.mint = mint
        self.tokens = 0
        self.cost = 0
        self.adds = 0
        self.born = slot
        self.last_add = -10 ** 9
        self.pend_buy = 0
        self.pend_sell = 0
        self.pend_since = slot
        self.banked = set()
        self.peak_px = 0.0
        self.last_bank = -10 ** 9
        self.backoff = 0
        self.door_banked = False
        self.bought = 0
        self.sold_any = False


class Bot:
    def __init__(self):
        self.cash = 10 * LAM
        self.caps_pos = 5
        self.caps_orders = 16
        self.coins = {}
        self.pos = {}
        self.wallet_mints = {}
        self.counter = 0
        self.first_ts = 0
        self.now_ts = 0
        self.first_slot = None
        self.slot = 0
        self.peak_eq = float(10 * LAM)
        self.realised = 0
        self.rt = set()
        self.bought_big = set()
        self.last_scan = -10 ** 9
        self.last_prune = 0
        self.pending_new = {}
        self.watch = set()

    def cid(self):
        self.counter += 1
        return "h%d" % self.counter

    def frac_elapsed(self):
        if self.first_ts and self.now_ts > self.first_ts:
            return (self.now_ts - self.first_ts) / WINDOW_S
        if self.first_slot is not None and self.slot > self.first_slot:
            return (self.slot - self.first_slot) / 54000.0
        return 0.0

    def equity(self):
        eq = float(self.cash)
        for mint, p in self.pos.items():
            c = self.coins.get(mint)
            if c and p.tokens > 0 and c.px > 0:
                eq += p.tokens * c.px * 0.985
        return eq

    @staticmethod
    def lane(rq_sol, age):
        if rq_sol >= 55:
            return "door"
        if rq_sol >= 16 or age > 3600:
            return "mid"
        return "fresh"

    def coin(self, mint, slot):
        c = self.coins.get(mint)
        if c is None:
            c = Coin(mint, slot)
            self.coins[mint] = c
        return c

    def note_reserves(self, c, ev, slot):
        vq = _int(ev.get("virtual_quote_reserves") or ev.get("virtual_sol_reserves"))
        vt = _int(ev.get("virtual_token_reserves"))
        rq = _int(ev.get("real_quote_reserves") or ev.get("real_sol_reserves"))
        if vq > 0:
            c.vq = vq
        if vt > 0:
            c.vt = vt
        if rq > 0 or c.rq == 0:
            if c.rq > 0 and rq < c.rq:
                c.trough_rq = rq if not c.trough_rq else min(c.trough_rq, rq)
            c.rq = rq
        c.seen = slot
        if c.px > c.peak_px:
            c.peak_px = c.px
        c.peak_rq = max(c.peak_rq, c.rq)
        if c.px > 0:
            c.px_hist[slot // 30] = c.px
            if len(c.px_hist) > 170:
                old = slot // 30 - 150
                for k in [k for k in c.px_hist if k < old]:
                    del c.px_hist[k]

    def on_hello(self, msg):
        lam = _int((msg.get("capital") or {}).get("lamports"))
        if lam > 0:
            self.cash = lam
            self.peak_eq = float(lam)
        caps = msg.get("caps") or {}
        self.caps_pos = max(1, _int(caps.get("max_open_positions"), 5))
        self.caps_orders = max(1, min(16, _int(caps.get("max_orders_per_batch"), 16)))

    def on_event(self, ev, slot):
        if not isinstance(ev, dict):
            return
        mint = ev.get("mint")
        if not isinstance(mint, str) or not mint:
            return
        etype = str(ev.get("type") or ev.get("event") or ev.get("kind") or "")
        eslot = _int(ev.get("slot"), slot)
        ts = _ts(ev.get("block_time") or ev.get("timestamp"))
        if ts:
            self.first_ts = self.first_ts or ts
            self.now_ts = max(self.now_ts, ts)
        c = self.coin(mint, eslot)
        if isinstance(ev.get("creator"), str) and ev["creator"]:
            c.creator = ev["creator"]
        if "Complete" in etype:
            c.complete = True
            self.note_reserves(c, ev, eslot)
            return
        self.note_reserves(c, ev, eslot)
        if "Create" in etype:
            user = ev.get("user")
            if isinstance(user, str) and user and not c.creator:
                c.creator = user
            return
        sol = _int(ev.get("quote_amount") or ev.get("sol_amount"))
        if sol <= 0:
            return
        is_buy = ev.get("is_buy")
        if is_buy is None:
            is_buy = ev.get("side") == "buy"
        user = ev.get("user") if isinstance(ev.get("user"), str) else ""
        if is_buy:
            c.total_buy += sol
            if user:
                wm = self.wallet_mints.get(user)
                if user not in c.buyers and len(c.buyers) < 900:
                    c.buyers.add(user)
                    if wm is not None and len(wm) >= 4:
                        c.recycled += 1
                if len(c.buyers) < 900 or user in c.buyer_sol:
                    tot = c.buyer_sol.get(user, 0) + sol
                    c.buyer_sol[user] = tot
                    c.top_buyer = max(c.top_buyer, tot)
                if wm is None:
                    if len(self.wallet_mints) < 60000:
                        self.wallet_mints[user] = {mint}
                elif len(wm) < 24:
                    wm.add(mint)
            c.flow.append((eslot, sol))
            c.flow_buy += sol
            if len(c.buyers) >= 8 and 2.0 * LAM <= c.rq <= 78 * LAM:
                self.watch.add(mint)
        else:
            c.flow.append((eslot, -sol))
            c.flow_sell += sol
            if c.rq > 0 and sol >= 0.05 * (c.rq + sol):
                c.whale_at = eslot
        c.flow_sums(eslot)

    def on_fill(self, f, slot):
        if not isinstance(f, dict) or not isinstance(f.get("mint"), str):
            return
        mint, side = f["mint"], f.get("side")
        filled = str(f.get("status") or "") == "filled"
        p = self.pos.get(mint)
        if side == "buy":
            self.pending_new.pop(mint, None)
            if p is not None:
                p.pend_buy = max(0, p.pend_buy - 1)
            if filled:
                q = _int(f.get("quote_lamports"))
                if q >= MIN_RT:
                    self.bought_big.add(mint)
                if p is None:
                    p = Pos(mint, slot)
                    self.pos[mint] = p
                p.bought += q
            elif p is not None:
                p.backoff = max(p.backoff, slot + 70)
        elif side == "sell" and p is not None:
            p.pend_sell = max(0, p.pend_sell - 1)
            if filled:
                q, tok = _int(f.get("quote_lamports")), _int(f.get("token_amount"))
                if p.tokens > 0 and tok > 0 and p.cost > 0:
                    self.realised += int(q - p.cost * min(1.0, tok / p.tokens))
                p.sold_any = True
                if mint in self.bought_big:
                    self.rt.add(mint)
            else:
                p.backoff = max(p.backoff, slot + 200)

    def on_account(self, acc, slot):
        if not isinstance(acc, dict):
            return
        cash = _int(acc.get("cash_lamports"), -1)
        if cash >= 0:
            self.cash = cash
        seen = set()
        for row in acc.get("positions") or []:
            if not isinstance(row, dict):
                continue
            mint, tok = row.get("mint"), _int(row.get("token_amount"))
            if not isinstance(mint, str) or tok <= 0:
                continue
            seen.add(mint)
            p = self.pos.get(mint) or Pos(mint, slot)
            self.pos[mint] = p
            p.tokens = tok
            if _int(row.get("cost_lamports")) > 0:
                p.cost = _int(row.get("cost_lamports"))
        for mint in sorted(list(self.pos)):
            if mint not in seen:
                p = self.pos.pop(mint)
                if p.sold_any and mint in self.bought_big:
                    self.rt.add(mint)
                c = self.coins.get(mint)
                if c is not None and p.bought > 0:
                    c.cool_until = slot + (420 if self.realised >= 0 else 1500)

    def decide(self, slot):
        orders = []
        eq = self.equity()
        self.peak_eq = max(self.peak_eq, eq)
        dd = 1.0 - eq / self.peak_eq if self.peak_eq > 0 else 0.0
        frac = self.frac_elapsed()
        banked = self.realised / LAM
        floor_frac = min(0.15, max(0.03, 0.15 - max(0.0, banked) * 0.018))
        avail = self.cash - eq * floor_frac
        flatten = frac >= 0.96
        urgency = frac > 0.5 and len(self.rt) < 28
        for mint in sorted(list(self.pending_new)):
            if slot - self.pending_new[mint] > 60:
                del self.pending_new[mint]
        for p in self.pos.values():
            if slot - p.pend_since > 90:
                p.pend_buy = p.pend_sell = 0
                p.pend_since = slot

        def sell(p, frac_tok, slip=600):
            tok = int(p.tokens * frac_tok)
            if tok <= 0 or p.pend_sell >= 2:
                return False
            orders.append({"side": "sell", "client_id": self.cid(),
                           "mint": p.mint, "token_amount": str(tok),
                           "max_slippage_bps": slip})
            p.pend_sell += 1
            p.pend_since = slot
            return True

        for mint in sorted(self.pos):
            if len(orders) >= self.caps_orders:
                break
            p, c = self.pos[mint], self.coins.get(mint)
            if p.tokens <= 0 or slot < p.backoff:
                continue
            if flatten:
                sell(p, 1.0, 900)
                continue
            if c is None or c.px <= 0:
                continue
            px = c.px
            p.peak_px = max(p.peak_px, px)
            gain = p.tokens * px / p.cost - 1.0 if p.cost > 0 else 0.0
            rq_sol = c.rq / LAM
            buy_r, sell_r = c.flow_sums(slot)
            cut = (c.complete or rq_sol >= 79
                   or (c.peak_rq > 0 and c.rq < 0.82 * c.peak_rq and rq_sol > 2)
                   or (slot - c.whale_at <= 4 and gain < 0.5)
                   or (sell_r > 1.5 * max(1, buy_r) and sell_r > 0.45 * LAM
                       and c.peak_px > 0 and px < 0.94 * c.peak_px)
                   or gain <= -0.15
                   or (p.cost > 0 and p.tokens * p.peak_px / p.cost - 1.0 > 0.60
                       and px < 0.80 * p.peak_px)
                   or (slot - p.born > 3200 and gain < 0.08 and buy_r <= sell_r)
                   or (urgency and mint not in self.rt
                       and slot - p.born > 1300 and gain < 0.04))
            if cut:
                sell(p, 1.0)
                continue
            if rq_sol >= 72 and not p.door_banked and gain > 0.15:
                if sell(p, 0.4):
                    p.door_banked = True
                continue
            done = False
            for i, lvl in enumerate(BANKS):
                if gain >= lvl and i not in p.banked:
                    if sell(p, 0.10):
                        p.banked.add(i)
                        p.last_bank = slot
                        done = True
                    break
            if done:
                continue
            if (gain > 0.30 and c.peak_px > 0 and px >= 0.97 * c.peak_px
                    and buy_r < 1.05 * max(1, sell_r)
                    and slot - p.last_bank > 260):
                sell(p, 0.10)
                p.last_bank = slot

        if flatten or dd > 0.42:
            return orders[:self.caps_orders]
        size_scale = 0.5 if dd > 0.13 else 1.0

        # hammer adds: winners only, rapat, pipelined
        if frac < 0.93:
            expo_cap = eq * min(0.68, 0.30 + max(0.0, banked) * 0.032)
            for mint in sorted(self.pos):
                if len(orders) >= self.caps_orders or avail <= MIN_RT:
                    break
                p, c = self.pos[mint], self.coins.get(mint)
                if c is None or c.complete or p.tokens <= 0:
                    continue
                if slot < p.backoff or p.pend_buy >= 4 or p.adds >= 40:
                    continue
                rq_sol = c.rq / LAM
                if rq_sol < 2.0 or rq_sol >= 78:
                    continue
                spacing = {"fresh": 9, "mid": 7, "door": 5}[
                    self.lane(rq_sol, slot - c.born)]
                if slot - p.last_add < spacing:
                    continue
                if c.px <= 0 or p.cost <= 0:
                    continue
                gain = p.tokens * c.px / p.cost - 1.0
                buy_r, sell_r = c.flow_sums(slot)
                if not (buy_r > 1.1 * max(1, sell_r) and buy_r > 0.12 * LAM):
                    continue
                if c.peak_px > 0 and c.px < 0.90 * c.peak_px:
                    continue
                if gain < -0.02 or (p.adds >= 3 and gain < 0.04):
                    continue
                if p.cost >= expo_cap:
                    continue
                amt = int(min(CAP_FRAC * c.rq, avail, expo_cap - p.cost)
                          * size_scale)
                if amt < MIN_RT:
                    continue
                orders.append({"side": "buy", "client_id": self.cid(),
                               "mint": mint, "quote_lamports": str(amt),
                               "max_slippage_bps": 400})
                p.pend_buy += 1
                p.pend_since = slot
                p.last_add = slot
                p.adds += 1
                avail -= amt

        open_slots = self.caps_pos - len(self.pos) - len(self.pending_new)
        if dd > 0.26 or frac >= 0.90 or open_slots <= 0 or avail <= MIN_RT:
            return orders[:self.caps_orders]
        if slot - self.last_scan < 5 and not urgency:
            return orders[:self.caps_orders]
        self.last_scan = slot

        cands = []
        for mint in sorted(self.watch):
            if mint in self.pos or mint in self.pending_new:
                continue
            c = self.coins[mint]
            if c.complete or slot < c.cool_until or c.entries >= 3:
                continue
            if slot - c.seen > 900:
                continue
            rq_sol = c.rq / LAM
            if rq_sol < 2.0 or rq_sol > 78:
                continue
            lane = self.lane(rq_sol, slot - c.born)
            need = 14 if lane == "fresh" else 20
            if urgency and mint not in self.rt:
                need = min(need, 9)
            if len(c.buyers) < need or c.total_buy <= 0:
                continue
            if c.top_buyer > 0.22 * c.total_buy:
                continue
            if c.creator and c.buyer_sol.get(c.creator, 0) > 0.15 * c.total_buy:
                continue
            if c.buyers and c.recycled > 0.50 * len(c.buyers):
                continue
            buy_r, sell_r = c.flow_sums(slot)
            if buy_r <= 1.35 * max(1, sell_r) or buy_r < 0.22 * LAM:
                continue
            if c.px <= 0 or c.peak_px <= 0:
                continue
            dip = 1.0 - c.px / c.peak_px
            old = c.px_ago(slot, 120)
            run120 = c.px / old - 1.0 if old > 0 else 0.0
            if dip > 0.42 or (run120 > 0.50 and dip < 0.06):
                continue
            absorbed = 0.06 <= dip <= 0.30 and c.rq > c.trough_rq * 1.05
            score = (len(c.buyers) + min(45.0, buy_r / LAM * 4.5)
                     + (22.0 if absorbed else 0.0)
                     + {"door": 12.0, "mid": 7.0, "fresh": 0.0}[lane]
                     - c.top_buyer / c.total_buy * 32.0)
            if urgency and mint not in self.rt:
                score += 25.0
            cands.append((-score, mint))
        cands.sort()
        for _neg, mint in cands:
            if open_slots <= 0 or len(orders) >= self.caps_orders \
                    or avail <= MIN_RT:
                break
            c = self.coins[mint]
            lane = self.lane(c.rq / LAM, slot - c.born)
            target = {"fresh": 0.28, "mid": 0.42, "door": 0.55}[lane] * LAM
            target *= min(2.5, max(0.6, eq / (10 * LAM)))
            amt = int(min(target, CAP_FRAC * c.rq, avail) * size_scale)
            if amt < MIN_RT:
                continue
            orders.append({"side": "buy", "client_id": self.cid(),
                           "mint": mint, "quote_lamports": str(amt),
                           "max_slippage_bps": 400})
            self.pending_new[mint] = slot
            c.entries += 1
            open_slots -= 1
            avail -= amt
        return orders[:self.caps_orders]

    def prune(self, slot):
        if slot - self.last_prune < 3000:
            return
        self.last_prune = slot
        for mint in sorted(list(self.coins)):
            c = self.coins[mint]
            if mint not in self.pos and slot - c.seen > 9000:
                del self.coins[mint]
                self.watch.discard(mint)
        self.watch = {x for x in self.watch
                      if x in self.coins and slot - self.coins[x].seen <= 900}


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if not isinstance(msg, dict):
            continue
        typ = msg.get("type")
        try:
            if typ == "hello":
                bot.on_hello(msg)
            elif typ == "batch":
                slot = _int(msg.get("slot"), bot.slot)
                bot.slot = slot
                if bot.first_slot is None:
                    bot.first_slot = slot
                for ev in msg.get("events") or []:
                    bot.on_event(ev, slot)
                for mk in msg.get("marks") or []:
                    if isinstance(mk, dict) and isinstance(mk.get("mint"), str):
                        bot.note_reserves(bot.coin(mk["mint"], slot), mk,
                                          _int(mk.get("slot"), slot))
                for f in msg.get("fills") or []:
                    bot.on_fill(f, slot)
                bot.on_account(msg.get("account"), slot)
                bot.prune(slot)
                orders = bot.decide(slot)
                out.write(json.dumps({"type": "reply", "seq": msg.get("seq"),
                                      "orders": orders},
                                     separators=(",", ":")) + "\n")
                out.flush()
            elif typ == "done":
                break
        except Exception:
            if typ == "batch":
                try:
                    out.write(json.dumps({"type": "reply",
                                          "seq": msg.get("seq"), "orders": []},
                                         separators=(",", ":")) + "\n")
                    out.flush()
                except Exception:
                    pass


if __name__ == "__main__":
    main()

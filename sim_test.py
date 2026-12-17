#!/usr/bin/env python3
"""Synthetic pumpfun-replay/v2 QA simulator: constant-product curves,
hidden fates, 2-slot latency, 1.25% fees, 1% reserve cap, 5 positions."""
import json
import random
import subprocess
import sys

LAM = 1_000_000_000
VT0 = 1_073_000_000_000_000
VQ0 = 30 * LAM


class Coin:
    def __init__(self, mint, fate, slot, rng):
        self.mint, self.fate, self.born = mint, fate, slot
        self.vq, self.vt, self.rq = float(VQ0), float(VT0), 0.0
        self.complete = self.dead = False
        self.creator = "creator_" + mint
        self.strength = rng.uniform(0.7, 1.6)
        self.life = rng.randint(6000, 14000) if fate == "runner" \
            else rng.randint(2500, 9000)

    @property
    def px(self):
        return self.vq / self.vt

    def buy(self, sol):
        net = sol * 0.9875
        tok = self.vt * net / (self.vq + net)
        self.vq += net
        self.vt -= tok
        self.rq += net
        self.complete = self.complete or self.rq >= 85 * LAM
        return tok

    def sell(self, tok):
        gross = self.vq * tok / (self.vt + tok)
        self.vq -= gross
        self.vt += tok
        self.rq = max(0.0, self.rq - gross)
        return gross * 0.9875

    def ev(self, slot, user, is_buy, sol, tok, t0):
        return {"type": "TradeEvent", "mint": self.mint, "slot": slot,
                "user": user, "creator": self.creator, "is_buy": is_buy,
                "sol_amount": str(int(sol)), "token_amount": str(int(tok)),
                "block_time": t0 + slot * 2 // 5,
                "virtual_sol_reserves": str(int(self.vq)),
                "virtual_token_reserves": str(int(self.vt)),
                "real_sol_reserves": str(int(self.rq))}


def run(seed, slots=54000):
    rng = random.Random(seed)
    proc = subprocess.Popen([sys.executable, "main.py"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)
    send = lambda o: (proc.stdin.write(json.dumps(o) + "\n"),
                      proc.stdin.flush())
    send({"type": "hello", "protocol": "agent-fun/replay/v2",
          "capital": {"lamports": str(10 * LAM)},
          "caps": {"max_open_positions": 5,
                   "max_order_bps_of_real_reserve": 100,
                   "max_orders_per_batch": 16}, "latency_slots": 2})
    coins, positions, pending, fills = {}, {}, [], []
    cash, orders_total, errors = 10.0 * LAM, 0, []
    bought_big, sold = set(), set()
    peak_eq, max_dd, t0, mint_n = cash, 0.0, 1_800_000_000, 0
    for slot in range(slots):
        events = []
        if rng.random() < 0.06:
            mint_n += 1
            fate = rng.choices(["runner", "dud", "flat", "rug"],
                               weights=[16, 44, 30, 10])[0]
            c = Coin("Mint%05d" % mint_n, fate, slot, rng)
            coins[c.mint] = c
            events.append({"type": "CreateEvent", "mint": c.mint, "slot": slot,
                           "user": c.creator, "creator": c.creator,
                           "block_time": t0 + slot * 2 // 5,
                           "virtual_sol_reserves": str(int(c.vq)),
                           "virtual_token_reserves": str(int(c.vt)),
                           "real_sol_reserves": "0"})
        for mint, c in list(coins.items()):
            if c.complete or c.dead:
                if mint not in positions and slot - c.born > 200:
                    del coins[mint]
                continue
            age = slot - c.born
            if age > c.life:
                c.dead = True
                continue
            if c.fate == "rug" and age > c.life * 0.55 and rng.random() < 0.02:
                tok = c.vt * 0.18
                events.append(c.ev(slot, c.creator, False, c.sell(tok), tok, t0))
                c.dead = True
                continue
            base = {"runner": 0.55, "dud": 0.30, "flat": 0.34,
                    "rug": 0.42}[c.fate]
            if rng.random() > base * c.strength:
                continue
            fade = max(0.05, 1.0 - age / c.life) if c.fate in ("dud", "rug") else 1.0
            buy_p = {"runner": 0.86, "dud": 0.62, "flat": 0.58,
                     "rug": 0.78}[c.fate]
            if c.fate == "dud" and age > c.life * 0.5:
                buy_p = 0.35
            user = "w%04d" % rng.randint(0, 4000)
            if rng.random() < buy_p:
                sol = min(rng.lognormvariate(-1.6, 0.9) * LAM * fade, 2.5 * LAM)
                events.append(c.ev(slot, user, True, sol, c.buy(sol), t0))
                if c.complete:
                    events.append({"type": "CompleteEvent", "mint": mint,
                                   "slot": slot,
                                   "block_time": t0 + slot * 2 // 5})
            else:
                sol = rng.lognormvariate(-2.0, 0.9) * LAM
                tok = min(sol / c.px if c.px else 0, c.vt * 0.05)
                events.append(c.ev(slot, user, False, c.sell(tok), tok, t0))
        due = [p for p in pending if p[0] <= slot]
        pending = [p for p in pending if p[0] > slot]
        for _es, o in due:
            mint, c = o["mint"], coins.get(o["mint"])
            fill = {"client_id": o["client_id"], "mint": mint,
                    "side": o["side"], "slot": slot}
            if c is None or c.complete:
                fill.update(status="rejected", quote_lamports="0",
                            token_amount="0")
            elif o["side"] == "buy":
                q = int(o["quote_lamports"])
                if q > 0.01 * c.rq + 1:
                    fill.update(status="rejected", quote_lamports="0",
                                token_amount="0")
                    errors.append(("cap", mint))
                elif mint not in positions and len(positions) >= 5:
                    fill.update(status="rejected", quote_lamports="0",
                                token_amount="0")
                elif q + 105000 > cash:
                    fill.update(status="rejected", quote_lamports="0",
                                token_amount="0")
                else:
                    tok = c.buy(q)
                    cash -= q + 105000
                    pos = positions.setdefault(mint, [0.0, 0.0])
                    pos[0] += tok
                    pos[1] += q
                    if q >= 10_000_000:
                        bought_big.add(mint)
                    fill.update(status="filled", quote_lamports=str(q),
                                token_amount=str(int(tok)))
            else:
                tok = int(o["token_amount"])
                pos = positions.get(mint)
                if not pos or tok > pos[0] * 1.0001:
                    fill.update(status="rejected", quote_lamports="0",
                                token_amount="0")
                else:
                    tok = min(tok, pos[0])
                    net = c.sell(tok)
                    cash += net - 105000
                    pos[1] *= 1 - tok / pos[0]
                    pos[0] -= tok
                    sold.add(mint)
                    if pos[0] <= 1:
                        del positions[mint]
                    fill.update(status="filled", quote_lamports=str(int(net)),
                                token_amount=str(int(tok)))
            fills.append(fill)
        marks = [{"mint": m, "slot": slot,
                  "virtual_quote_reserves": str(int(coins[m].vq)),
                  "virtual_token_reserves": str(int(coins[m].vt)),
                  "real_quote_reserves": str(int(coins[m].rq))}
                 for m in sorted(positions) if m in coins]
        account = {"cash_lamports": str(int(cash)),
                   "positions": [{"mint": m, "token_amount": str(int(v[0])),
                                  "cost_lamports": str(int(v[1]))}
                                 for m, v in sorted(positions.items())]}
        send({"type": "batch", "seq": slot + 1, "slot": slot,
              "events": events, "marks": marks, "fills": fills,
              "account": account})
        fills = []
        line = proc.stdout.readline()
        if not line or len(line.encode()) > 65536:
            errors.append(("reply", slot))
            break
        reply = json.loads(line)
        if reply.get("seq") != slot + 1 or len(reply.get("orders") or []) > 16:
            errors.append(("protocol", slot))
        for o in reply.get("orders") or []:
            orders_total += 1
            amt = o.get("quote_lamports") if o["side"] == "buy" \
                else o.get("token_amount")
            if not isinstance(amt, str) or not amt.isdigit() \
                    or o["client_id"].startswith("_"):
                errors.append(("order", o))
            pending.append((slot + 2, o))
        eq = cash + sum(v[0] * coins[m].px * 0.985
                        for m, v in positions.items() if m in coins)
        peak_eq = max(peak_eq, eq)
        max_dd = max(max_dd, 1 - eq / peak_eq)
    final = cash + sum(v[0] * coins[m].px * 0.9875
                       for m, v in positions.items() if m in coins)
    send({"type": "done"})
    proc.stdin.close()
    proc.wait(timeout=10)
    pnl, rt = (final - 10 * LAM) / LAM, len(bought_big & sold)
    print("seed=%d pnl=%+.3f RT=%d DD=%.1f%% orders=%d open=%d errors=%d %s"
          % (seed, pnl, rt, max_dd * 100, orders_total, len(positions),
             len(errors), errors[:3]))
    return pnl, rt, max_dd, errors


def edge_cases():
    proc = subprocess.Popen([sys.executable, "main.py"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)
    msgs = [{"type": "hello", "capital": {"lamports": "10000000000"}},
            {"type": "batch", "seq": 1, "slot": 1, "events": [], "marks": [],
             "fills": [], "account": {"cash_lamports": "10000000000",
                                      "positions": []}},
            {"type": "batch", "seq": 2, "slot": 2,
             "events": [{"type": "CompleteEvent", "mint": "X"}],
             "fills": [{"mint": "X", "side": "sell", "status": "rejected"}],
             "account": {"cash_lamports": "10000000000", "positions": []}},
            {"type": "done"}]
    out, _ = proc.communicate("\n".join(json.dumps(m) for m in msgs)
                              + "\nnot json\n", timeout=10)
    assert [json.loads(x)["seq"] for x in out.strip().splitlines()] == [1, 2]
    print("edge cases OK")


if __name__ == "__main__":
    edge_cases()
    for s in [int(x) for x in sys.argv[1:]] or [1, 2, 3, 4]:
        run(s)

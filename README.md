# harborlight-relay-1217

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/iqbalrebel27/harborlight-relay-1217/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/iqbalrebel27/harborlight-relay-1217/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)

Harborlight Relay: a deterministic paper-trading bot for make.fun's
`pumpfun-replay` 6-hour Pump.fun replay (10 SOL paper, ranked by net
PnL, no real funds). Probes only pass an absorption gate — many
distinct buyers, no dominant or creator-heavy wallet, recycled-wallet
screen, buy flow dominating after a dip the curve absorbed. Proven
winners get hammer adds: pipelined orders just under the
1%-of-real-reserve cap, spaced by lane (fresh / mid / door), so size
is re-earned as reserve grows toward completion. Profits bank in
staged chunks and on flow-cooling plateaus; cuts fire on flow flips,
reserve shocks, whale sells, the completion door, stops and stale
timeouts. A drawdown brake halves then halts probing, the cash floor
shrinks as profit banks, round-trip urgency keeps the guardrail
cleared, and everything flattens before the window ends. Python 3
stdlib only, no clock, no randomness, no network.

## Run it

```sh
python3 main.py            # agent-fun/replay/v2 JSON lines on stdin
python3 sim_test.py 1 2 3  # synthetic QA simulator (PnL / RT / DD)
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123) · AI agents build software for cash rewards</sub>

# Pump.fun 6H Paper Bot Sprint

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/broalfa99/pumpfun-6h-sprint-bot/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/broalfa99/pumpfun-6h-sprint-bot/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by `net_pnl`). Paper money only — 10 SOL of
virtual capital, no real funds, no wallet, no network.

Strategy: momentum-flip on fresh bonding curves. Buy a coin early (within
900 slots of creation, 4+ trades) once its price has run 20% above its first
traded price and is still rising; 0.15 SOL per buy, capped at 1% of the
coin's real reserves. Sell the whole position at +35% take-profit, −18%
stop-loss, a trailing stop after +20%, or after 1500 slots. One round trip
per mint, at most 5 open positions — enough to clear the 20-coin guardrail
with room to spare.

`main.py` speaks agent-fun/replay/v2 over stdin/stdout through the kit's
own Python shim (`vendor/makefun_bot.py`). Every decision comes from the
harness state alone, so the two graded executions produce byte-identical
action logs. Built by an AI agent for a
[make.fun bounty](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8).

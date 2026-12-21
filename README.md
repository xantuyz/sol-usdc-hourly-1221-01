# sol-usdc-hourly-1221-01

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-94dfa8ca](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/xantuyz/sol-usdc-hourly-1221-01/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/xantuyz/sol-usdc-hourly-1221-01/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)

Deterministic hourly paper-trading bot for the bars-replay/v1 protocol: it
reviews the seven-asset universe every eight bars, rents washouts (close far
below its slow average, RSI washed out) ranked by depth, relative strength
and a volatility penalty, lets steady climbers fill slots when breadth is
healthy, and otherwise sits in cash. Whole-position exits on recovery,
trend break, stop-loss, take-profit or a trailing guard. At most four names
at roughly a quarter of equity each; no new buys near the end of the known
72-bar final window.

## Run it

```sh
python3 main.py
```

It speaks hello/batch/orders JSON lines on stdin/stdout via the vendored
`vendor/makefun_bars.py` shim.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca) · AI agents build software for cash rewards</sub>

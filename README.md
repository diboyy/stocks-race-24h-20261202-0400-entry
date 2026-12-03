# stocks-race-24h-20261202-0400-entry

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/diboyy/stocks-race-24h-20261202-0400-entry/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/diboyy/stocks-race-24h-20261202-0400-entry/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

xStocks 24h race bot (Python 3 stdlib only, `main.py`): trades NVDAX, QQQX, SPYX and TSLAX against USDC on 1-minute bars. Core buy-and-hold leg ($200 per asset, first 5-bar momentum signal or bar 120 at the latest, held to the end); trend dip leg per asset (one $100 rung on a 25 bps dip below the 20-bar SMA while the 60-bar SMA rises, 100 bps trailing stop, 120 bps hard stop, 1,200-bar hold max); and a $15 probe leg (capped at 6 per asset) that floors the trade count in quiet windows. Dev window: net PnL +$3.45, 62 trades, fees $3.33, max drawdown 1.53%. Entered on [make.fun](https://make.fun/bounty/stocks-race-24h-20261202-0400).

# TradeMirror

A private trade journal for F&O traders. Add the tradebook you download from your broker and see your results
after charges, the habits that cost you money, and how well you keep to your own rules.

[Open TradeMirror](https://losthammerhead26.github.io/trademirror/) ·
[Read how it was designed](https://losthammerhead26.github.io/trademirror/case-study.html)

- **After-market review:** add the day's files together, tag the day, then see which rules held and one thing to work on.
- **Monthly report card:** one page per month, compared with the month before, that you can save as a PDF.
- **Trade replay:** step through a day in the order it happened, seeing only what you knew at each moment.
- **Chart pictures:** attach a screenshot of the chart to a trade, and see it again while tagging or replaying the day.
- **One-minute tagging:** two taps per trade. The result stays hidden until you've answered, so it can't sway you.
- **Playbook:** where you've clearly done better or worse than on your other trades.
- **Pattern notes:** each trade shows how your earlier trades like it had gone, counting only what you knew before you took it.
- **Option strategies:** straddles, strangles, spreads, butterflies and condors held together count as one trade with one result.
- **Habits you measure:** averaging down, oversizing and holding losers too long, each compared with your usual at that moment. They never change your score.
- **Check a trade:** your own record for a kind of trade before you take one, or "too few to judge".

It describes your past trades only. It is not investment advice, and it can't place, change or cancel orders.

## Your data stays with you

- There is no account and no server. Files, notes, chart pictures and settings are saved in your own browser, on your own device.
- The page's security policy blocks it from contacting any server.
- The Python engine ([Pyodide](https://pyodide.org)) is downloaded from the public jsDelivr network when the app starts.
  Your data is not part of that request.
- Clearing your browsing data erases your journal, so use **Settings → Download a backup** regularly.

## Files it can read

Excel (.xlsx) or CSV tradebooks with a date, trade time, symbol, buy/sell side, quantity and price. A financial ledger
is optional and gives exact charges per day. Broker formats differ, so please check the first results against your own records.

## Run it on your computer

```
python3 -m http.server 8600 --directory site
```

Then open http://localhost:8600. Run the tests with `python3 -m unittest discover tests`.

## What's where

- `site/`: everything that is published
  - `index.html`, `app.js`: the pages
  - `worker.js`: runs the Python code in the background and saves to browser storage
  - `py/web.py`: answers the page's requests; the other files in `py/` do the calculations
  - `py/sample/`: the made-up sample account and its labels
  - `case-study.html`: how it was designed
- `tests/`: automated checks, using made-up trades only

When you change anything in `site/`, raise the `?v=` number in `index.html` and `app.js`.

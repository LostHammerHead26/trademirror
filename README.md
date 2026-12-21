# TradeMirror

A private trade journal for F&O traders. Add the tradebook you download from your broker and see your results
after charges, the habits that cost you money, and how well you keep to your own rules.

It describes your past trades only. It is not investment advice, and it can't place, change or cancel orders.

## Your data stays with you

- There is no account and no server. Files, notes and settings are saved in your own browser, on your own device.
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
- `sample/make_sample.py`: creates the made-up sample trades
- `tests/`: automated checks, using made-up trades only

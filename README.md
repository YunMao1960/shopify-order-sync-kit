# Shopify Order Sync Kit

Keep one current Google Sheets row per Shopify order, including after a retry or fulfillment update.

[**Download the complete kit (.zip, v1.0.1)**](https://github.com/YunMao1960/shopify-order-sync-kit/releases/download/v1.0.1/shopify-order-sync-kit.zip) · [SHA-256 checksum](https://github.com/YunMao1960/shopify-order-sync-kit/releases/download/v1.0.1/SHA256SUMS.txt) · [Watch the 30-second live test](https://drive.google.com/file/d/1jsYcjjltdHwIhs74--rHsDpP34M7v8sz/view?usp=drivesdk)

**Try it offline, without accounts or credentials.** Unzip the download, open a terminal in the extracted folder and run the following with Python 3.10 or later. The demo uses synthetic orders and runs entirely on your computer.

```sh
python offline_demo.py --export local-demo-events.json
```

**For a live connection**, you need local Python 3.10+, your own Shopify development store and an app owned by that same Shopify organization, a Make account, and a Google account with a private Sheet. Keep your computer awake and online while collecting. The collector sends changed snapshots to Make. Make writes each revision to a reserved **Events** row, and **Orders** shows one current row per identifiable order. [Project page](https://sites.google.com/view/flow-workbench/toolkit?utm_source=github&utm_medium=referral&utm_campaign=shopify_order_sync_kit) · [Installation tutorial](https://sites.google.com/view/flow-workbench/tutorial?utm_source=github&utm_medium=referral&utm_campaign=shopify_order_sync_kit)

To inspect the offline result, run `node check-view.cjs local-demo-events.json` with Node.js 18 or later. The fixture shows #1001 fulfilled and #1002 flagged for review. The record with no ID stays in Events.

## Connect your own accounts

1. Create a private Google Sheet with **Events** and **Orders** tabs. Copy the 11 headers from the installation guide, add `CurrentOrders.gs` in Extensions → Apps Script, then put `=FW_ORDERS(Events!A2:K)` in Orders cell A2.
2. Import `shopify-orders.blueprint.json` in Make. Create your own API-key-protected webhook, authorize Google Sheets and select your **Events** tab. Check the RAW column mappings and keep sequential processing off so the scenario can return its write receipt. [Public Make scenario](https://us2.make.com/public/shared-scenario/1PL4jclP68k/shopify-order-sync-kit)

   Need a Make account? I may earn a commission if you sign up through this link and later purchase a paid Make plan. [Sign up for Make](https://www.make.com/en/register?pc=flowworkbench&affiliateSource=github_shopify)

3. Install a `read_orders` app in a Shopify development store owned by the same organization as the app. Configure protected order-data access for your use. Use a synthetic order to test your setup.
4. Enable the instant scenario and run the first sync from a computer with internet access. Replace the example date with the UTC start of your own test window. The collector prompts for the five values described in the connection worksheet. [Connection worksheet](CONNECTIONS-EXAMPLE.txt)

```sh
python orders.py sync --state store.sqlite --since YYYY-MM-DDT00:00:00Z --limit 10
python orders.py log --state store.sqlite
```

Allow two minutes for Shopify indexing. For later runs, keep the same database and omit `--since`. The command runs once. When the computer sleeps or powers off, collection pauses. After an interruption, rerun with the original database to retry pending deliveries. [Full setup, recovery and limits](START-HERE.txt)

## What the live test verified

In a development store on 4 December 2026, a zero-value order reached Orders row 2. Reading the same revision again left the sheet unchanged. After fulfillment and one rejected webhook delivery, the collector retried its pending revision. Events retained two versions. Orders still showed one row and its status changed to FULFILLED. Two distinct Shopify client-credentials grants also read the same order.

| Observed action | Make credits |
| --- | ---: |
| First order write | 3 |
| Unchanged local re-read | 0 |
| Webhook request rejected before scenario execution | 0 |
| Successful fulfillment update after recovery | 3 |

Each completed delivery used one credit for the trigger, one for the Sheets write and one for the response. An additional setup probe used three credits, bringing the full test session to nine. Check your own Make history for failed or repeated runs that enter the scenario.

## Feedback

Share the affected module and a redacted error message when reporting a setup issue. [Flow Workbench feedback](https://docs.google.com/forms/d/e/1FAIpQLSd4HrMg0nAeqpEX5HCsqZjhfRsRV1kB1q6ojM29CD9YYviHag/viewform)

## License

The original collector, offline replay and spreadsheet view scripts are available under the [MIT License](LICENSE). See [license scope and third-party notices](LICENSE-SCOPE.md) for the covered files and the terms for other kit materials.

# Shopify Order Sync Kit

Keep one current Google Sheets row per Shopify order. A Python collector on your computer reads an owned Shopify store and sends changed snapshots to a Make webhook. Make writes each snapshot to a reserved row on the **Events** tab. The **Orders** tab shows the latest known version for each Shopify order ID.

The kit is for store operators who can install a read-only Shopify app, connect their own private Google Sheet to Make and run Python locally. [Toolkit and download](https://sites.google.com/view/flow-workbench/toolkit?utm_source=github&utm_medium=referral&utm_campaign=shopify_order_sync_kit) · [Installation tutorial](https://sites.google.com/view/flow-workbench/tutorial?utm_source=github&utm_medium=referral&utm_campaign=shopify_order_sync_kit) · [30-second demo](https://drive.google.com/file/d/1jsYcjjltdHwIhs74--rHsDpP34M7v8sz/view?usp=drivesdk)

## See the result locally

Extract the kit or clone this repository. Run the synthetic example from its root using Python 3.10 or later. The optional second command uses Node.js 18 or later to check the same view function that runs in Google Sheets.

```sh
python offline_demo.py --export local-demo-events.json
node check-view.cjs local-demo-events.json
```

The fixture shows one current row for each identifiable order. Order #1001 ends fulfilled. Order #1002 is flagged for review. The record with no ID stays in Events. This replay uses local loopback services.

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

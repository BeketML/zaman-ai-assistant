# Data and analytics Lambdas

Standalone AWS Lambda functions, each one file with the entry point `lambda_handler(event, context)`.

| Function | Input | Output | Called by |
| --- | --- | --- | --- |
| `deep-analytics.py` | `user_id`, `start_date`, `end_date` | Spending categories, bad habits, product suggestions, recommendations; also saved to `user_info` | Dashboard, router agent |
| `get_transactions.py` | `user_id`, `start_date`, `end_date` | Transactions of the period | Dashboard charts |
| `get_user_info.py` | `user_id` | Saved analysis of the user | Nothing in this repository |
| `web_search.py` | `message` | Answer and citations from Perplexity `sonar` | `deep-analytics.py`, router agent |

Dates are `YYYY-MM-DD`. `user_id` must be numeric for the transactions table.

Variables are listed in [.env.example](.env.example), packages in [requirements.txt](requirements.txt).

Three of these functions return no CORS headers. Turn on CORS in the Function URL settings of the ones the browser calls.

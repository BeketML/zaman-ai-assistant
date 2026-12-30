# AI services

Python AWS Lambda functions. Every file or folder is one function with the entry point `lambda_handler(event, context)`.

| Function | Handler | What it does |
| --- | --- | --- |
| `main-router/` | `main_router_agent.lambda_handler` | Talks to the user and calls the other functions as tools; keeps sessions and chat history |
| `habit-manager/` | `habit_manager_agent.lambda_handler` | Creates, lists, updates and deletes good habits |
| `payment-manager/` | `payments_manager_agent.lambda_handler` | Lists mandatory payments and pays them from the balance |
| `zaman-goal-gen.py` | `zaman-goal-gen.lambda_handler` | Creates goals from free text, updates and deletes them, moves money between balance and goal |
| `zaman-compare.py` | `zaman-compare.lambda_handler` | Finds the user with the most similar spending; no LLM |
| `usb_audio_processor.py` | `usb_audio_processor.lambda_handler` | Converts an S3 recording to WAV with `ffmpeg` and starts a SageMaker async job |
| `usb_transcript_processor.py` | `usb_transcript_processor.lambda_handler` | Turns the job result from SNS into a transcript in S3 |

The router, habit, payment and goal agents run a plain tool-use loop over `bedrock-runtime` `invoke_model`; there is no agent framework.

## Request format

The router accepts a direct invocation or an HTTP body:

```json
{ "user_id": "1", "message": "Show my goals", "session_id": "optional" }
```

It answers with `response`, `requires_input`, `session_id`, `user_id` and, when it waits for the user, `action` (`ask_user` or `request_approval`). Send the same `session_id` to continue a session.

## Deployment notes

- Keep `config.py` next to its handler: each agent imports its own copy.
- Variables are listed in [.env.example](.env.example), packages in [requirements.txt](requirements.txt). Package the dependencies with the function or in a layer.
- The functions need IAM access to their DynamoDB tables and Bedrock. The router also needs `lambda:InvokeFunction`. The audio functions need S3 and SageMaker, and an `ffmpeg` binary.
- DynamoDB tables and indexes used here:

| Table | Key | Indexes |
| --- | --- | --- |
| goals | `goal_id` | `user_id-index`, `user_id-timestamp-index` |
| good habits | `habit_id` | `user_id-index`, `user_id-timestamp-index` |
| payments | `required_payment_id` | `user_id-index` |
| users | `user_id` | - |
| `user_info` (saved analysis) | `user_id` (string) | - |
| sessions | `session_id` | TTL attribute: `ttl` |
| chat history | `message_id` | `user_id-timestamp-index` |

# Zaman AI Assistant

**A banking assistant that helps people plan goals, understand their spending and pay regular bills by chatting with an AI agent.**

![Hackathon](https://img.shields.io/badge/HackNU-2025-blue)
![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![AWS Lambda](https://img.shields.io/badge/AWS-Lambda%20%7C%20Bedrock%20%7C%20DynamoDB-FF9900)
![Express](https://img.shields.io/badge/Express-4-000000?logo=express&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)

A prototype built at HackNU 2025 for the Zaman Bank challenge. This repository brings together the AI services, the REST API and the web app, which used to live in separate repositories.

## What it does

- **Chat with a router agent.** A Claude model on Amazon Bedrock picks the right tool: goals, habits, payments, spending analysis, comparison with a similar user or web search.
- **Goals.** The agent turns free text such as "save 500,000 tenge for a laptop by June" into goals, works out the missing payment, cost or deadline, and moves money between the balance and a goal.
- **Spending analysis.** Transactions are grouped into 15 categories. The model points out weak spots and writes recommendations that mention Zaman Bank products.
- **Payments and habits.** The assistant lists mandatory payments, pays them from a demo balance and keeps a list of good habits.
- **Web search.** Questions about bank products and inflation go to Perplexity, with links to the sources.
- **Dashboard.** Goals, balance, payments, charts and recommendations in one place.
- **Voice.** The chat page takes speech through the browser and reads answers aloud with ElevenLabs or the browser voice.

## Architecture

```mermaid
flowchart LR
    subgraph web["frontend/ (React)"]
        dash[Dashboard]
        chat[Chat]
        voice["Voice chat<br/>canned answers"]
    end

    api["backend/<br/>Express API"]

    subgraph agents["ai-services/ (Lambda)"]
        router[Router agent]
        habit[Habit agent]
        pay[Payment agent]
        goal[Goal agent]
        compare[User comparison]
    end

    subgraph data["lambdas/"]
        deep[deep-analytics]
        tx[get_transactions]
        info[get_user_info]
        search[web_search]
    end

    db[(DynamoDB)]
    bedrock[Claude on Amazon Bedrock]
    pplx[Perplexity API]
    tts[ElevenLabs]

    dash --> api --> db
    dash --> deep
    dash --> tx --> db
    chat --> router
    chat --> tts
    voice --> tts
    router --> habit & pay & goal & compare & deep & search
    router & habit & pay & goal & compare & deep --> db
    info --> db
    router & habit & pay & goal & deep -.-> bedrock
    deep --> search --> pplx
```

The browser calls the Express API and three Lambda Function URLs. The router invokes the other functions through the AWS SDK. The Express API and the agents never call each other, they share the same DynamoDB tables.

There is also a separate transcription pipeline that the web app does not use yet:

```mermaid
flowchart LR
    rec[(S3 recording)] --> audio[usb_audio_processor] --> sm[SageMaker async endpoint]
    sm --> sns[SNS] --> tr[usb_transcript_processor] --> out[(S3 transcript)]
```

## Components

| Folder | Stack | Role | Author |
| --- | --- | --- | --- |
| [`ai-services/`](ai-services/README.md) | Python, Bedrock, DynamoDB | Router and specialised agents, user comparison, audio transcription | Beket Nurzhanov |
| [`lambdas/`](lambdas/README.md) | Python, pandas, Bedrock, Perplexity | Spending analysis, transactions, saved analysis, web search | Beket Nurzhanov |
| [`backend/express/`](backend/express) | Node.js 18+, Express 4, DynamoDB | REST API for goals, habits, users, balance and payments | Dulatbay, Erdos06 |
| [`frontend/`](frontend/README.md) | React 19, Vite, Tailwind CSS 4, Recharts | Web app: login, dashboard, chat, voice chat | Dulatbay, Erdos06 |

<details>
<summary>REST API</summary>

| Route | Methods |
| --- | --- |
| `/health` | GET |
| `/api/goals`, `/api/habits`, `/api/users`, `/api/payments` | GET, POST |
| `/api/<resource>/:id` | GET, PUT, DELETE |
| `/api/goals/user/:userId`, `/api/habits/user/:userId`, `/api/payments/user/:userId` | GET |
| `/api/goals/:goalId/topup` | POST |
| `/api/users/email/:email` | GET |
| `/api/users/:userId/balance` | GET |
| `/api/users/:userId/balance/init`, `/api/users/:userId/balance/topup` | POST |
| `/trigger/payment/:userId` | POST, body `{"payment_ids": []}` |

</details>

## Repository layout

```text
.
├── ai-services/
│   ├── main-router/                  router agent
│   ├── habit-manager/                habit agent
│   ├── payment-manager/              payment agent
│   ├── zaman-goal-gen.py             goal agent
│   ├── zaman-compare.py              comparison with a similar user
│   ├── usb_audio_processor.py        recording -> SageMaker
│   └── usb_transcript_processor.py   SageMaker result -> transcript
├── lambdas/
│   ├── deep-analytics.py             spending analysis
│   ├── get_transactions.py
│   ├── get_user_info.py
│   └── web_search.py
├── backend/express/                  REST API
└── frontend/                         web app
```

## Running it

> [!NOTE]
> These steps come from the code and the original project files. They were not re-run after the repositories were merged. There is no infrastructure code: tables, functions and Function URLs have to be created by hand.

```bash
git clone https://github.com/BeketML/zaman-ai-assistant.git
cd zaman-ai-assistant
```

**1. AWS.** Create the DynamoDB tables and indexes listed in [ai-services/README.md](ai-services/README.md#deployment-notes), plus a transactions table with a numeric `user_id` partition key. Its items need `date` (`YYYY-MM-DD`), `amount`, `type` and `details`. Deploy each Python function as an AWS Lambda with its variables. Give `main-router`, `deep-analytics`, `get_transactions` and `web_search` a Function URL, with CORS enabled for the first three.

**2. Backend**, on port 3000 by default:

```bash
cd backend/express
cp .env.example .env
npm install
npm run dev
```

**3. Frontend:**

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

There is no sign-up page. Create a user with `POST /api/users` and log in with its `user_id`. Pass a numeric `user_id`, because the transactions table expects a number.

## Configuration

Each part has an `.env.example` with every variable. The main ones:

| Variable | Used by | Meaning |
| --- | --- | --- |
| `MODEL_ID` | agents, `deep-analytics` | Claude model or inference profile on Bedrock |
| `REGION_NAME` | Python functions | AWS region |
| `*_AGENT_ARN`, `WEB_SCRAPPER_ARN` | `main-router` | Functions the router can call |
| `*_TABLE`, `*_TABLE_NAME` | all services | DynamoDB table names |
| `WEB_SEARCH_LAMBDA_URL` | `deep-analytics` | Function URL of `web_search` |
| `PERPLEXITY_API_KEY` | `web_search` | Perplexity API key |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` | backend | DynamoDB access |
| `VITE_API_BASE_URL`, `VITE_CHAT_URL`, `VITE_ANALYTICS_URL`, `VITE_TRANSACTIONS_URL` | frontend | Service URLs |
| `VITE_ELEVENLABS_API_KEY` | frontend | Text to speech; visible to anyone who opens the site |

## Limitations

This is a hackathon prototype, not software for real money or real customers.

- **No authentication.** The login page only checks that the user ID exists and ignores the password. The API and the Lambdas trust any `user_id` they receive.
- **The voice chat page is a mock-up.** It answers with random prepared phrases. The chat page is the one connected to the agents.
- **The web app does not keep a chat session.** It does not send `session_id` back, so the approval step works only for API clients that do. The router still sees the last five messages.
- **Not wired up:** the transcription pipeline, `get_user_info`, `/trigger/payment` and good habits on the dashboard. The SageMaker model is not part of this repository.
- **Generated financial data can be wrong.** If the web search fails, the analysis falls back to hard-coded sample products and savings figures. Charts also show sample numbers when there is no data.
- **Balances are only partly safe.** The Python agents move money in DynamoDB transactions, the Express API reads and writes in separate steps.
- **Interface languages.** The web app is mostly in Russian. The agents are told to answer in the language of the question.
- There are no automated tests.

## Team

| Who | Part | Original repository |
| --- | --- | --- |
| [Beket Nurzhanov](https://github.com/BeketML) | AI services and Lambdas | this one |
| [Dulatbay](https://github.com/Dulatbay) | Backend and frontend | [zaman-back](https://github.com/Dulatbay/zaman-back), [zaman-front](https://github.com/Dulatbay/zaman-front) |
| [Erdos06](https://github.com/Erdos06) | Backend and frontend | [zaman-back](https://github.com/Dulatbay/zaman-back), [zaman-front](https://github.com/Dulatbay/zaman-front) |

The backend and the frontend were written by Dulatbay and Erdos06 and imported here as a snapshot, then adjusted. Their commit history is in the original repositories. Access keys, service addresses and files with demo transactions or design materials were removed from the imported code.

## License

No license file is included, because the imported backend and frontend were published without one. All rights stay with their authors.

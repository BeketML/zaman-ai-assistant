# Zaman frontend

React 19 + Vite + Tailwind CSS 4 single-page app.

| Route | Page | Data |
| --- | --- | --- |
| `/login` | User ID form (the password is not checked) | Express API |
| `/` | Dashboard: goals, balance, mandatory payments, spending habits, charts | Express API, analytics and transactions Lambdas |
| `/chat` | Text chat with voice input and spoken answers | Router Lambda, browser speech recognition, ElevenLabs |
| `/voice-chat` | Voice chat demo with canned answers | Browser speech recognition, ElevenLabs |

```bash
cp .env.example .env   # then fill in the URLs
npm install
npm run dev
```

Voice settings are described in [ELEVENLABS_SETUP.md](ELEVENLABS_SETUP.md) (in Russian).
See the [root README](../README.md) for the whole system.

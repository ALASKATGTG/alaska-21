# ALASKA 21

Telegram Mini App for a 36-card, multiplayer 21-point game using non-purchasable, non-transferable demo points only.

## Structure
- `webapp/`: React + TypeScript + Vite Mini App
- `backend/`: FastAPI API and WebSocket room feed

## Local development
### Backend
```bash
cd backend
python -m venv .venv
# activate the environment, then:
pip install -r requirements.txt
uvicorn app.main:app --reload
```

### Web app
```bash
cd webapp
npm install
npm run dev
```

Set `VITE_API_URL` to the backend URL. For Telegram authentication set `BOT_TOKEN` in the backend environment. Never expose the bot token in frontend variables.

This starter is a social game prototype. It does not accept deposits, wagers, paid entry, cash-outs, or transfers of points.

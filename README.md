# TravelEase (Trip Planner)

A travel web app that plans a trip for you with AI, finds hotels, and lets you keep a map-based scrapbook of places you visited.

## What it does

- AI trip advisor: you enter where you start, where you go, dates, budget and interests. A Flask server gathers hotels and flights (Amadeus API) and top attractions (Google Places), then asks a Llama 3 model on Groq to write a day-by-day plan. You get the plan, a map of the places in it, and a PDF download.
- Chat about your trip: ask follow-up questions and the AI answers with your current plan in mind. Answers can be read out loud (text to speech with gTTS).
- Hotel search: Next.js API routes call the Amadeus test API for hotel lists and offers.
- Scrapbook: pin memories on a Google Map. Entries are saved in MongoDB.
- Community chat: a small live chat room using Socket.IO (live two-way messages between browsers).
- Pages for bus tickets, train tickets, holiday packages and feedback, plus sign-in with Clerk.

## Stack

- Frontend: Next.js 15 (App Router), React 19, TypeScript, Tailwind CSS, shadcn/ui, Framer Motion, Clerk
- AI backend: Python, Flask, Groq (Llama 3 70B), LangChain conversation memory, ReportLab (PDF), gTTS
- Realtime: Node.js, Express, Socket.IO (`backend/server.js`)
- Data and APIs: MongoDB, Amadeus, Google Maps and Places

## Project structure

```
frontend/              Next.js app
  app/                 pages (ai-trip-advisor, scrap-books, feedback, ...)
  app/api/             server routes: amadeus/*, entries (MongoDB), maps-key
  components/          page sections, ScrapMap, shadcn/ui components
backend/
  c3_4_flask.py        Flask API the AI trip advisor page calls (port 5000)
  final_c_flask.py     older Flask version (with api/chat_routes.py)
  server.js            Express + Socket.IO server for community chat (port 3500)
```

## Setup and run

You need Node.js, Python 3, MongoDB and `ffmpeg` (used for voice input).

### 1. Frontend

```bash
cd frontend
npm install
npm run dev          # http://localhost:3000
```

Create `frontend/.env.local` with:

```
NEXT_PUBLIC_GOOGLE_MAPS_API_KEY=
AMADEUS_CLIENT_ID=
AMADEUS_CLIENT_SECRET=
MONGODB_URI=          # defaults to mongodb://localhost:27017
```

Clerk also needs its keys (`NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY`), as in Clerk's Next.js setup.

### 2. AI backend (Flask)

There is no requirements file yet. Install the packages the code imports:

```bash
cd backend
pip install flask flask-cors groq "langchain<1" langdetect requests gTTS soundfile reportlab
export GROQ_API_KEY=...
export AMADEUS_API_KEY=...
export AMADEUS_API_SECRET=...
export GOOGLE_API_KEY=...      # Google Places
python c3_4_flask.py           # http://127.0.0.1:5000
```

### 3. Community chat server (optional)

```bash
cd backend
npm install
npm start            # Socket.IO on http://localhost:3500
```

## Why

Planning a trip means jumping between flight sites, hotel sites, maps and blogs. I wanted one place that builds a full plan from a few inputs, lets you ask questions about it, and keeps your travel memories on a map afterwards.

## What I learned

- Grounding an LLM with real data: I fetch hotels, flights and attractions first and put them in the prompt, so the plan uses real options instead of made-up ones.
- Keeping chat context with LangChain conversation memory, so follow-up questions know about the current plan.
- Handling OAuth client-credential tokens (Amadeus) inside Next.js API routes, so secret keys stay on the server.
- Live messaging with Socket.IO, including CORS setup between two local servers.
- Making PDFs on the server with ReportLab and streaming audio back with gTTS.

## Team

Built with [CodewithMK180105](https://github.com/CodewithMK180105) and [Rajshah64](https://github.com/Rajshah64).

## License

MIT License with Claude Restriction. See [LICENSE](LICENSE).

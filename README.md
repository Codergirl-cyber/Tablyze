# Tablyze

Tablyze is an AI-powered data analysis application that lets you upload CSV files or selectable-table PDFs, inspect and clean datasets interactively, explore statistical profiles and charts, export reports, and ask grounded questions using the Data Agent.

Built with **Next.js**, **FastAPI**, **Pandas**, **NumPy**, **Recharts**, **Supabase**, and **Groq / Gemini / Ollama**.

---

## Features

- Drag-and-drop or browse upload for CSV and PDF files (up to 10 MB)
- PDF table and searchable text extraction via PyMuPDF and `pdfplumber`
- Summary statistics, heuristic column classification, missing value analysis, and correlation heatmap
- Interactive Data Explorer with search, filtering, sorting, pagination, and column controls
- Reversible Data Cleaning pipeline with preview, apply, undo, reset, optimistic revision checks, and cleaned CSV export
- Advanced statistical analytics (distributions, skewness, IQR/Z-score outliers, group-by aggregations, time trends, deterministic insights)
- Grounded Data Agent investigating the active cleaned dataset revision (plus extracted PDF narrative context) with safe step tracing
- Report generation (client-side PDF export and server-side ReportLab PDF archived in Supabase Storage)

---

## Tech Stack

### Frontend
- Next.js 16 (App Router, Turbopack)
- React 19
- TypeScript 5
- Tailwind CSS v4
- Recharts
- Framer Motion
- `html2canvas-pro` and `jspdf` (client-side dashboard PDF export)

### Backend
- FastAPI & Uvicorn (Python >= 3.12)
- Pandas & NumPy
- PyMuPDF & `pdfplumber`
- ReportLab (archived analysis JSON PDF)
- Supabase Python SDK (Postgres + private Storage)
- Redis client (optional; upload caching is currently disabled via `UPLOAD_CACHE_ENABLED = False`)

### AI Providers
- Groq API (OpenAI-compatible chat completions)
- Google Gemini API
- Ollama (local models)

---

## Getting Started

### Prerequisites
- Python 3.12+
- Node.js 20+
- A Supabase project configured with [`supabase/schema.sql`](./supabase/schema.sql)

### Backend Setup

```bash
cd backend
python -m venv venv

# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt
copy .env.example .env   # Windows (or: cp .env.example .env)
uvicorn main:app --reload
```

Backend runs at `http://localhost:8000`.

Run the backend test suite:

```bash
cd backend
python -m unittest discover -s tests
```

### Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

Frontend runs at `http://localhost:3000`.

Check frontend lint, types, and production build:

```bash
cd frontend
npm run lint
npx tsc --noEmit
npm run build
```

---

## Environment Variables

Copy [`backend/.env.example`](./backend/.env.example) to `backend/.env` and fill in your values. Never commit real credentials or `.env` files.

```env
LLM_PROVIDER=groq
LLM_MODEL=llama-3.3-70b-versatile
LLM_TIMEOUT_SECONDS=60
MAX_AGENT_STEPS=5

GROQ_API_KEY=your_groq_api_key_here
GEMINI_API_KEY=your_gemini_api_key_here
OLLAMA_BASE_URL=http://localhost:11434

SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SECRET_KEY=your_supabase_secret_key_here
SUPABASE_STORAGE_BUCKET=bucket1

# Optional (used only by backend/test_supabase.py)
SUPABASE_PUBLISHABLE_KEY=your_supabase_publishable_key_here

# Optional (unused while UPLOAD_CACHE_ENABLED = False)
REDIS_URL=redis://localhost:6379/0
CACHE_TTL=3600

CORS_ORIGINS=http://localhost:3000
```

Frontend server-side API proxy routes read `BACKEND_URL` (with fallback to `NEXT_PUBLIC_API_URL`, then `http://127.0.0.1:8000`).

### Frontend Authentication (Supabase Auth)

Copy [`frontend/.env.example`](./frontend/.env.example) to `frontend/.env.local` and configure your Supabase project values:

```env
NEXT_PUBLIC_SUPABASE_URL=https://your-project.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=your_supabase_publishable_key_here
```

- `/` remains public so visitors can access the landing experience and `sample.csv` demo.
- `/login` and `/signup` handle email/password authentication.
- `/auth/callback` exchanges email confirmation codes for a session cookie.
- `/dashboard` requires an authenticated session and redirects unauthenticated visitors to `/login?next=/dashboard`.

In Supabase Auth settings, add your local and deployed `/auth/callback` URLs to the allowed redirect URLs.

### Supabase persistence

The upload endpoint stores each uploaded CSV or PDF and an archived analysis PDF in the private Supabase Storage bucket `bucket1`, alongside the analysis record in `public.dataset_analyses`. The dashboard receives a temporary signed link (7-day expiry) to download the archived PDF.

1. Create a Supabase project.
2. Run [`supabase/schema.sql`](./supabase/schema.sql) in the SQL Editor for that project.
3. Configure `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, and optionally `SUPABASE_STORAGE_BUCKET` in `backend/.env`.
4. Restart the backend.

Keep `SUPABASE_SECRET_KEY` server-side only. Row-level security is enabled with no client access policies, and the storage bucket is private. Uploads return an explicit error if Supabase is unconfigured or persistence fails.

### PDF text, table, and OCR extraction

The backend uses PyMuPDF and `pdfplumber` to read selectable PDF text and tables. PDFs must contain at least one usable table with a consistent column layout; text-only or scanned PDFs are rejected. Searchable PDF text is also passed as untrusted evidence to the Data Agent.

---

## Project Structure

```text
tabexplain/
├── backend/
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── agent.py
│   │   ├── llm.py
│   │   ├── llm_client.py
│   │   ├── state.py
│   │   └── tools.py
│   ├── tests/
│   ├── advanced_analytics.py
│   ├── analysis.py
│   ├── cache.py
│   ├── cleaning.py
│   ├── main.py
│   ├── pdf_processing.py
│   ├── persistence.py
│   ├── reporting.py
│   ├── test_supabase.py
│   ├── .env.example
│   ├── pyproject.toml
│   ├── requirements.txt
│   └── vercel.json
├── frontend/
│   ├── app/
│   │   ├── api/
│   │   ├── components/
│   │   ├── lib/
│   │   ├── globals.css
│   │   ├── layout.tsx
│   │   └── page.tsx
│   ├── public/
│   │   └── sample.csv
│   ├── eslint.config.mjs
│   ├── next.config.ts
│   ├── package.json
│   └── tsconfig.json
├── supabase/
│   └── schema.sql
├── LICENSE
└── README.md
```

---

## Future Improvements

- Durable multi-user dataset persistence and authentication
- Multiple dataset comparison and saved analysis history
- Multi-table and OCR-capable PDF extraction
- Asynchronous background processing and streaming agent updates

---

## License

This project is licensed under the MIT License.

## Author

**Shruti Bhute**

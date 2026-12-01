# ER-PSScripter

<div align="center">
  <img src="./images/logo.png" alt="ER-PSScripter Logo" width="200"/>
  <h1>ER-PSScripter</h1>
  <p><strong>AI-driven PowerShell Script Generator & Snippet Manager</strong></p>
</div>

## Overview
ER-PSScripter is a production-ready application designed to analyze, manage, and generate high-quality PowerShell scripts. Leveraging AI and best practices, it turns requirements into PSScriptAnalyzer-compliant code.

## Project ecosystem

- [Agent instructions](AGENTS.md)
- [Project profile](https://github.com/Eidolf/ER-KnowledgeBase/blob/main/Projects/ER-PSScripter/README.md) (private)
- [Knowledge-Platform](https://github.com/Eidolf/Knowledge-Platform)

## Architecture
- **Backend**: FastAPI (Python) + Pydantic + SQLAlchemy (SQLite/Postgres)
- **Frontend**: React + Vite + TypeScript
- **Security**: OAuth2, Helmet, CORS, Rate Limiting
- **DevOps**: GitHub Actions for CI/CD, Containerization, GHCR Registry
- **AI**: Hybrid RAG System (Local Embeddings + Cloud Generation)

## Getting Started

### Prerequisites
- Python 3.11+
- Node.js 20+
- Docker

### Installation

1. Clone the repository
   ```bash
   git clone https://github.com/user/ER-PSScripter.git
   cd ER-PSScripter
   ```

2. Start Backend
   ```bash
   cd backend
   pip install poetry
   poetry install
   poetry run uvicorn app.main:app --reload
   ```

3. Start Frontend
   ```bash
   cd frontend
   npm install
   npm run dev
   ```

4. Setup Environment (`.env`)
   Create a `.env` file in the root directory to configure the Docker environment, especially for optional features like the local LLM.

   ```bash
   # Environment Configuration for ER-PSScripter

   # Enable Docker Compose Profiles
   # Uncomment 'llm' to enable the built-in Ollama service (~4GB RAM usage)
   # COMPOSE_PROFILES=llm
   COMPOSE_PROFILES=
   ```
   *Tip: Use `COMPOSE_PROFILES=llm` if you want to use the completely offline, built-in AI service.*

## Key Features (New)
- **Hybrid AI Config**: Configure local or cloud providers for embeddings and generation independently.
- **RAG Learning**: The system learns from your existing snippets.
- **Function Detection**: Automatically tags PowerShell functions with `ƒ` badge.

## Documentation
- [Architecture](./docs/architecture/overview.md)
- [Contributing](./docs/contributing.md)
- [API Docs](http://localhost:13021/docs)
- [Knowledge evolution and limitations](./IMPLEMENTATION_SUMMARY.md)
- [Offline knowledge benchmark](./backend/benchmarks/README.md)

Reviewed knowledge facts, corrections and experiences can be managed through the
authenticated knowledge facts API. New entries start as private candidates;
project-scoped entries require an owned project. Evidence and test references are
user assertions, not automatically verified. The generator can apply optional
project, product, version and module scope. Semantic validation is limited and
does not guarantee correctness. The application backup does not include knowledge
or snippet versions: use a complete database backup before migrations or rollback.

### Improving an existing script with a local model

- The user-supplied [Exchange calendar baseline](backend/benchmarks/Exchange-CalendarSettings.ps1)
  is an unmodified regression input, **not a working or safe production script**.
  Import it as a whole script through Snippet Library, then explicitly select it
  under Generator > Select Context. It is not automatically imported into a database.
- Start the Compose `llm` profile, install an Ollama model with
  `scripts/pull-model.sh <model>`, and select **Local (Built-in / Offline)** as
  LLM provider. Set **Built-in Ollama model** to the installed model name and
  test the connection. This setting is independent of the cloud model name.
  Select local embeddings too if prompts must not go to an external embedding
  provider. The local embedding model may need an initial download.
- Select the baseline and enter the requested change. Search uses the prompt
  and technical identifiers from explicitly selected scripts; reviewed private
  facts still require matching scope. The model receives the complete selected
  script and is asked to preserve existing behavior and return the full script.
  Use a model/context window large enough for both the input and full output.
  A small model can still produce incorrect or incomplete results; inspect and
  test the result in a non-production environment, including WhatIf, GUI
  bindings and Exchange permissions. Parser validation does not prove correctness.
- A negative rating creates private, unverified feedback. It does not train model
  weights or automatically become knowledge. To make a correction reusable,
  find its `candidate_id` via authenticated `GET /api/v1/generator/feedback`,
  then submit `POST /api/v1/knowledge/facts/{candidate_id}/review` with a
  reviewed correction, for example:

  ```json
  {
    "status": "reviewed",
    "note": "Checked against documentation and regression test",
    "feedback_correction": {
      "entity_id": 123,
      "parameter_name": "ResourceDelegates",
      "meaning": "Recipient identities acting as resource delegates.",
      "value_type": "identity",
      "cardinality": "many",
      "kind": "correction",
      "prior_decision": "The generated code treated delegates as a Boolean.",
      "test_reference": "path/to/your-regression-test",
      "evidence": [
        {
          "source": "Microsoft Learn",
          "reference": "https://learn.microsoft.com/en-us/powershell/module/exchangepowershell/set-calendarprocessing"
        }
      ]
    }
  }
  ```

  Replace the example entity ID, decision and test reference with verified
  values. For project feedback include its original `project_id` inside
  `feedback_correction`; optionally add matching product, version and module
  scope. Source evidence and test references are assertions, not automatically
  checked. Only reviewed matching facts are included in later prompts; deleting
  feedback deletes its linked correction. Positive ratings are recorded but do
  not train the model. The review workflow currently requires the API.

The Knowledge Explorer includes an interactive relationship graph with category
filters and multiple layouts. Some schema-join edges are inferred from shared
column names and must be verified against documentation. Removing a knowledge
source deactivates it rather than deleting it: its identity, URL, entities,
relations, private facts and review history remain available. Inactive sources
can be reactivated and are not crawled. Stop the crawler before deactivation.

## Deployment

### Quick Deployment (Portainer / Docker Compose)

1.  **Create Stack**: Create a new stack in Portainer (or a `docker-compose.yml` file) with the following content:

    ```yaml
    version: '3.8'

    services:
      backend:
        image: ghcr.io/eidolf/er-psscripter/backend:latest
        restart: unless-stopped
        ports:
          - "13021:8000"
        environment:
          - PROJECT_NAME=ER-PSScripter
          - SECRET_KEY=changethiskeyinproduction # CHANGE THIS
          - BACKEND_CORS_ORIGINS=["http://localhost:13020", "http://localhost:5173", "http://localhost:13021"]
          
          # Database
          - POSTGRES_SERVER=db
          - POSTGRES_USER=app_user
          - POSTGRES_PASSWORD=secure_password # CHANGE THIS
          - POSTGRES_DB=psscripter_db
        depends_on:
          - db
        volumes:
          - ./data/backend:/app/data

      frontend:
        image: ghcr.io/eidolf/er-psscripter/frontend:latest
        restart: unless-stopped
        ports:
          - "13020:80"
        depends_on:
          - backend

      db:
        image: pgvector/pgvector:pg15
        restart: unless-stopped
        environment:
          - POSTGRES_USER=app_user
          - POSTGRES_PASSWORD=secure_password # CHANGE THIS
          - POSTGRES_DB=psscripter_db
        volumes:
          - ./data/postgres:/var/lib/postgresql/data
    ```

2.  **Access & Setup**:
    *   Open the frontend (e.g., `http://your-server:13020`).
    *   You will be prompted to **Create an Admin Account** on the first visit.
    *   Enter your desired email and password to initialize the system.
    *   *Note: If the system was pre-seeded (e.g., in development), the defaults are `admin@example.com` / `admin`.*

3.  **Environment Variables**:
    *   **SECURITY**: Change `SECRET_KEY` and `POSTGRES_PASSWORD` for production use.

### Docker Images
Images are automatically built and pushed to GitHub Container Registry (GHCR) on every release:
*   Backend: `ghcr.io/eidolf/er-psscripter/backend:latest`
*   Frontend: `ghcr.io/eidolf/er-psscripter/frontend:latest`

## License
AGPL-3.0-only

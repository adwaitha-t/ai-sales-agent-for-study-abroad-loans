# AI Sales Agent for Study Abroad Education Loans

An AI-powered sales automation platform that manages the customer acquisition journey for a study-abroad education loan provider — from initial lead engagement and qualification to loan recommendations, application initiation, and follow-up management.

Built using **Python, FastAPI, Google Gemini API, and SQLite**, the system combines conversational AI, business tools, policy guardrails, and automated reporting to simulate an intelligent sales operations workflow.

> **Project context:** This is an independent demonstration project inspired by the study-abroad lending business model of Leap Finance. All loan products, financial figures, eligibility criteria, and business policies are illustrative. This project is not affiliated with Leap Finance.

---

## Overview

Traditional loan sales processes involve repetitive customer interactions, manual lead qualification, follow-up coordination, and fragmented reporting.

This project explores how an AI agent can automate these activities through a tool-driven conversational workflow.

The agent can understand customer requirements, retrieve relevant product information, invoke business tools, handle objections, and determine the next appropriate sales action.

The system also includes policy validation, human escalation, conversation analysis, lead scoring, and management reporting.

## Key Features

### 1. Conversational Sales Agent
- Engages new and returning leads through a customer chat interface.
- Understands customer requirements and conversation context.
- Uses Gemini-powered reasoning and function calling.
- Supports a mock mode for testing without an API key.

### 2. Lead Qualification and Loan Recommendations
- Collects relevant customer information.
- Evaluates eligibility using predefined business rules.
- Calculates illustrative loan estimates and EMI.
- Recommends suitable loan options based on customer requirements.

### 3. Objection Handling
- Addresses customer concerns about loan terms and eligibility.
- Handles competitor comparisons using available knowledge.
- Uses product information to generate context-aware responses.

### 4. Business Tools and Sales Actions
The agent interacts with business tools to perform operations such as:
- Customer profile management
- Eligibility checks
- Loan quotations and EMI calculations
- Discount policy validation
- Application initiation
- Callback scheduling
- Follow-up management
- Human escalation
- Customer opt-out handling

### 5. Guardrails and Policy Enforcement
- Validates loan-related claims against available information.
- Prevents unauthorized discounts and unsupported guarantees.
- Detects customer opt-out requests.
- Enforces consent and communication quiet hours.
- Supports escalation when human intervention is necessary.

### 6. Autonomous Follow-ups
- Identifies leads requiring additional engagement.
- Plans follow-up actions based on conversation context.
- Supports multiple communication channels.
- Respects consent and opt-out preferences.

### 7. Analytics and Management Reporting
- Analyzes customer conversations.
- Tracks lead activity and sales outcomes.
- Generates daily management reports.
- Provides recommended actions for sales teams.
- Includes AI quality monitoring through the admin dashboard.

### 8. Evaluation and Benchmarking
- Scenario-based agent evaluation.
- Knowledge-grounded question answering.
- LLM-based response quality assessment.
- Model benchmarking and performance comparison.

---

## System Architecture

The application follows a modular architecture in which the conversational agent coordinates business operations through specialized tools.

```text
             Customer
                 |
                 v
        Customer Chat Interface
                 |
                 v
          FastAPI Backend
                 |
                 v
        AI Agent Orchestrator
                 |
          Gemini API
                 |
        +--------+---------+
        |        |         |
        v        v         v
     Knowledge  Business  Guardrails
     Retrieval   Tools    & Policies
        |        |         |
        +--------+---------+
                 |
                 v
          SQLite Database
                 |
        +--------+---------+
        |                  |
        v                  v
   Conversation         Analytics
     Analysis            Engine
        |                  |
        +--------+---------+
                 |
                 v
          Admin Dashboard
                 |
                 v
       Management Reports
```

## Technology Stack

| Layer | Technologies |
|---|---|
| Programming Language | Python |
| Backend Framework | FastAPI |
| AI Integration | Google Gemini API |
| Database | SQLite |
| Knowledge Retrieval | BM25 |
| Frontend | HTML, CSS, JavaScript |
| Data Processing | Python |
| Evaluation | Custom evaluation framework |
| Deployment Configuration | Render |
| Containerization | Docker |
| Version Control | Git, GitHub |

## AI Model Configuration

The application uses configurable Gemini models for different workloads.

| Model configuration | Responsibility |
|---|---|
| Primary agent model | Conversational reasoning and tool calling |
| Fallback model | Alternative model during primary model failures |
| Analysis model | Structured conversation analysis |
| Reporting and QA model | Management reporting and quality evaluation |

The exact model IDs are configured through the application's model settings and should be verified against the models available to the configured Gemini API account.

## Project Structure

```text
ai-sales-agent/
│
├── app/
│   ├── agent.py
│   ├── analyst.py
│   ├── channels.py
│   ├── config.py
│   ├── db.py
│   ├── followups.py
│   ├── guardrails.py
│   ├── knowledge.py
│   ├── learning.py
│   ├── llm.py
│   ├── main.py
│   ├── mock_llm.py
│   ├── reports.py
│   ├── scheduler.py
│   ├── scoring.py
│   └── tools.py
│
├── data/
│   ├── knowledge/
│   ├── seed_leads.json
│   └── universities.json
│
├── docs/
│   ├── 01-business-understanding.md
│   ├── 02-architecture.md
│   ├── 03-model-selection.md
│   ├── 04-evaluation-framework.md
│   ├── 05-unit-economics.md
│   ├── 06-limitations-and-roadmap.md
│   └── 07-demo-guide.md
│
├── evals/
│   ├── benchmark.py
│   ├── run_evals.py
│   └── scenarios.json
│
├── reports/
├── static/
│   ├── admin.html
│   ├── index.html
│   └── style.css
│
├── Dockerfile
├── render.yaml
├── requirements.txt
├── .env.example
└── README.md
```

## Getting Started

### Prerequisites

- Python 3.10 or later (use the version supported by your dependencies).
- Git.
- Google Gemini API key (optional for mock mode).
- pip.

### 1. Clone the repository

```bash
git clone https://github.com/adwaitha-t/ai-sales-agent-for-study-abroad-loans.git

cd ai-sales-agent-for-study-abroad-loans
```

### 2. Create a virtual environment

**Windows PowerShell**

```powershell
py -m venv .venv

.venv\Scripts\activate
```

**Linux / macOS**

```bash
python3 -m venv .venv

source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a local `.env` file using the example configuration.

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
```

**Linux / macOS**

```bash
cp .env.example .env
```

Add your Gemini API key:

```env
GEMINI_API_KEY=your_gemini_api_key
```

Generate an API key through [Google AI Studio](https://aistudio.google.com/apikey).

Never commit your actual `.env` file or API credentials to GitHub.

### 5. Run the application

```bash
uvicorn app.main:app --reload
```

Open the application in your browser:

| Interface | Local URL |
|---|---|
| Customer Chat | http://localhost:8000 |
| Admin Dashboard | http://localhost:8000/admin |

The application supports a mock mode without an API key for basic interface and workflow testing.

---

## Docker Deployment

Build the Docker image:

```bash
docker build -t ai-sales-agent .
```

Run the container:

```bash
docker run -p 8000:8000 --env-file .env ai-sales-agent
```

The application will be available at:

```text
http://localhost:8000
```

## Cloud Deployment

The repository includes a `render.yaml` configuration and a Dockerfile for deployment.

A typical deployment workflow:

1. Push the project to GitHub.
2. Connect the repository to Render.
3. Create a new Blueprint deployment.
4. Configure the required environment variables.
5. Deploy and verify the customer interface and admin dashboard.

For production deployment, configure persistent storage for SQLite or use a production database. Do not expose administrative credentials or API keys in frontend code or public URLs.

The public application URL can be added here after successful deployment:

**Live Demo:** https://ai-sales-agent-study-abroad-loans.netlify.app/

## Evaluation

The project includes an evaluation framework for testing the agent's behavior across different sales scenarios.

Run the evaluation suite:

```bash
python -m evals.run_evals --report
```

Run model benchmarking:

```bash
python -m evals.benchmark
```

Evaluation areas include:

- Lead qualification
- Loan recommendation quality
- Objection handling
- Knowledge retrieval
- Discount policy compliance
- Consent and opt-out enforcement
- Human escalation
- Response quality

Generated evaluation outputs are stored in the `evals/results/` and `docs/` directories.

Actual evaluation scores should be reported after running the test suite.

## Safety and Limitations

- Customer records use synthetic demonstration data.
- Loan figures, eligibility criteria, and financial policies are illustrative.
- WhatsApp and SMS interactions are simulated.
- Real email communication is restricted through an allowlist.
- Consent, opt-out, and quiet-hour rules are implemented in application logic.
- The system is a demonstration and is not intended to approve or issue real financial loans.

## Future Improvements

- Integration with production communication channels.
- Persistent production database and improved data management.
- More extensive evaluation across customer profiles and sales scenarios.
- Advanced lead conversion prediction.
- Improved observability, latency monitoring, and cost tracking.
- Production-grade authentication and role-based access control.

---

## Author

**Adwaitha-t**

GitHub: [@adwaitha-t](https://github.com/adwaitha-t)

---

*An independent AI engineering project exploring conversational agents, tool orchestration, business automation, and intelligent sales workflows.*

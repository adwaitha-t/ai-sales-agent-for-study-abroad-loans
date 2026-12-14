AI Sales Agent – Study Abroad Education Loans
An AI-powered sales automation system for a study-abroad education loan provider, inspired by the business model of Leap Finance.

This project explores how an AI agent can automate the loan sales process, from the first customer interaction to lead qualification, loan recommendations, application initiation, and follow-up management.

The system uses Google's Gemini API to understand customer queries, make decisions, interact with business tools, and generate sales insights.

Note: This is an independent demonstration project. All loan products, rates, policies, and financial figures are illustrative.

Features
Lead Engagement: Handles conversations with new and existing leads through chat, simulated WhatsApp, email, and browser-based voice.
Lead Qualification: Collects customer information and evaluates eligibility based on predefined business rules.
Loan Recommendations: Suggests suitable loan options based on customer requirements.
Objection Handling: Responds to customer concerns and handles competitor comparisons.
Discount Management: Enforces predefined discount policies and prevents unauthorized offers.
Application Processing: Guides eligible customers toward loan applications and provisional sanctions.
Follow-up Automation: Schedules callbacks and follow-ups while respecting customer consent and communication preferences.
Human Escalation: Transfers conversations requiring human intervention.
Sales Analytics: Tracks lead activity, conversion-related metrics, and agent performance.
Automated Reports: Generates daily management reports with business insights and recommended actions.
Technology Stack
Component	Technology
Backend	Python, FastAPI
Database	SQLite
AI Models	Google Gemini API
Knowledge Retrieval	BM25
Frontend	HTML, CSS, JavaScript
Deployment	Render
Containerization	Docker
Evaluation	Custom evaluation framework
Project Structure
ai-sales-agent/
│
├── app/
│   ├── agent.py
│   ├── tools.py
│   ├── guardrails.py
│   ├── llm.py
│   ├── analyst.py
│   ├── followups.py
│   ├── reports.py
│   ├── learning.py
│   ├── scoring.py
│   └── knowledge.py
│
├── data/
│   └── knowledge/
│
├── docs/
│
├── evals/
│
├── reports/
│
├── static/
│
├── Dockerfile
├── render.yaml
├── requirements.txt
├── .env.example
└── README.md
How the System Works
A customer initiates a conversation through an available interface.
The AI agent understands the customer's requirements and retrieves relevant information from the knowledge base.
The agent uses business tools to check eligibility, calculate loan estimates, and recommend suitable options.
Guardrails validate responses and enforce business policies.
Based on the conversation, the agent can initiate an application, schedule a follow-up, or escalate the interaction.
Conversation data is analyzed to generate lead insights and management reports.
AI Model Configuration
The project uses different Gemini models for different workloads:

Model	Purpose
gemini-3.8-flash	Primary conversational agent
gemini-3.6-flash	Fallback model
gemini-3.5-flash-lite	Conversation analysis
gemini-4-carbon	Reporting and quality evaluation
Running Locally
1. Clone the repository
git clone https://github.com/adwaitha-t/ai-sales-agent.git
cd ai-sales-agent
2. Create a virtual environment
Windows:

py -m venv .venv
.venv\Scripts\activate
Linux/macOS:

python3 -m venv .venv
source .venv/bin/activate
3. Install dependencies
pip install -r requirements.txt
4. Configure environment variables
Copy the example environment file:

Windows PowerShell:

Copy-Item .env.example .env
Linux/macOS:

cp .env.example .env
Add your Gemini API key to .env:

GEMINI_API_KEY=your_api_key
Get an API key from Google AI Studio.

5. Start the application
uvicorn app.main:app --reload
The application will be available at:

Customer interface: http://localhost:8000
Admin dashboard: http://localhost:8000/admin
The application also supports mock mode without an API key for basic interface and workflow testing.

Docker
Build and run the application:

docker build -t sales-agent .
docker run -p 8000:8000 --env-file .env sales-agent
Evaluation and Testing
The project includes an evaluation framework to test different aspects of agent performance.

Run the evaluation suite:

python -m evals.run_evals --report
Run model benchmarking:

python -m evals.benchmark
The evaluation framework covers:

Lead qualification scenarios
Knowledge-based question answering
Agent response quality
Business policy compliance
Model performance comparisons
Generated evaluation outputs are stored in evals/results/ and the docs/ directory.

Deployment
The project includes deployment configuration through render.yaml and a Dockerfile.

Deployment workflow:

Push the repository to GitHub.
Connect the repository to Render.
Create a new Blueprint deployment.
Configure GEMINI_API_KEY and PUBLIC_BASE_URL.
Deploy the application.
Configure sensitive environment variables through Render rather than committing them to the repository.

Documentation
Additional project documentation is available in docs/:

Business problem and requirements
System architecture
Model selection and benchmarking
Evaluation framework
Unit economics
Limitations and future improvements
Demo walkthrough
Safety and Limitations
Customer records use synthetic data.
WhatsApp and SMS interactions are simulated.
Real email communication is restricted through an allowlist.
Customer consent, opt-outs, and communication quiet hours are enforced through application logic.
Loan figures and business policies are illustrative and should not be interpreted as actual financial offers.
Future Improvements
Integrate real communication channels.
Improve lead qualification using historical conversion data.
Expand evaluation coverage across more customer scenarios.
Improve reporting and conversion analytics.
Introduce additional monitoring for agent reliability and response quality.
Built with Python, FastAPI, Gemini API, and SQLite.

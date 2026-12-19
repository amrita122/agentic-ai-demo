
from openai import OpenAI
from pathlib import Path
import os
import sys

MODEL = "openai/gpt-oss-120b"
LOG_DIR = Path("failure-logs")
REPORT_FILE = Path("ai-agent/report.md")

MAX_TOTAL_CHARS = 12000
MAX_FILE_CHARS = 5000

# Process the most useful diagnostic files first.
PRIORITY = {
    "cd-deploy.log": 1,
    "ci-build.log": 2,
    "TEST-": 3,
    "cd-build-push.log": 4,
}


def create_client():
    api_key = os.getenv("GROQ_API_KEY")

    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing.")

    return OpenAI(
        api_key=api_key,
        base_url="https://api.groq.com/openai/v1"
    )


def get_priority(path):
    name = path.name

    for pattern, priority in PRIORITY.items():
        if name == pattern or name.startswith(pattern):
            return priority

    return 5


def collect_logs():
    if not LOG_DIR.exists():
        raise FileNotFoundError("failure-logs directory not found.")

    files = [
        path for path in LOG_DIR.rglob("*")
        if path.is_file()
        and path.suffix.lower() in {".log", ".txt", ".xml"}
    ]

    # Local testing fallback
    if not files:
        local_log = Path("ai-agent/build.log")
        if local_log.exists():
            files = [local_log]

    files.sort(key=lambda path: (get_priority(path), str(path)))

    if not files:
        raise FileNotFoundError("No diagnostic files found.")

    sections = []
    total_chars = 0

    print("Available diagnostic files:")

    for path in files:
        print(f"- {path}")

    for path in files:
        remaining = MAX_TOTAL_CHARS - total_chars

        if remaining <= 0:
            break

        try:
            content = path.read_text(
                encoding="utf-8",
                errors="replace"
            )
        except OSError as error:
            print(f"Could not read {path}: {error}")
            continue

        limit = min(MAX_FILE_CHARS, remaining)

        # Keep the end of each log, where the failure
        # and exit-code messages commonly appear.
        content = content[-limit:]

        if not content.strip():
            continue

        sections.append(
            f"\n===== FILE: {path.name} =====\n{content}\n"
        )

        total_chars += len(content)

        print(f"Included {path.name}: {len(content)} characters")

    if not sections:
        raise RuntimeError("No readable diagnostic content found.")

    print(f"Total input characters: {total_chars}")

    return "\n".join(sections)


def analyze_failure(logs):
    client = create_client()

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "system",
                "content": """
You are an expert DevOps failure investigation agent.

PROJECT ARCHITECTURE:

- Source code: Spring Boot BankApp.
- CI: GitHub Actions with Maven and Java 17.
- Docker image build and push: Docker Buildx.
- Container registry: GitHub Container Registry (GHCR).
- Deployment target: Ubuntu EC2 instance.
- Deployment connection: SSH.
- Runtime: Docker container.
- Docker network: bankapp.
- Candidate container: bankapp-candidate.
- Application container: bankapp.
- Application port: 8080.
- EC2 candidate host port: 8081.
- Deployment health check: curl http://localhost:8081/login.
- Environment configuration: /home/ubuntu/bankapp.env.

INVESTIGATION RULES:

1. Analyze every supplied file separately.
2. Prioritize deployment and CI failure logs over successful build logs.
3. Identify the exact failed command and error message.
4. Distinguish confirmed root causes from possible causes.
5. Never suggest Kubernetes, ECS, or unrelated infrastructure.
6. Do not invent missing log evidence.
7. Never execute commands or modify infrastructure.
8. Recommend safe, project-specific remediation.
9. Require human approval before changes.

Generate a Markdown incident report containing:

1. Failure Summary
2. Failed Pipeline Stage
3. Confirmed Root Cause
4. Exact Log Evidence
5. Why the Failure Occurred
6. Recommended Fix for This Architecture
7. Validation Steps
8. Human Approval Required

If the logs show a port conflict, identify the port and explain
how to safely investigate which process or container owns it.
Do not recommend blindly stopping containers.
"""
            },
            {
                "role": "user",
                "content": "Investigate these CI/CD diagnostics:\n\n" + logs
            }
        ],
    )

    return response.choices[0].message.content


def main():
    try:
        logs = collect_logs()
        report = analyze_failure(logs)

        REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
        REPORT_FILE.write_text(report, encoding="utf-8")

        print("\nAI failure analysis completed.")
        print(f"Report saved to: {REPORT_FILE}")

    except Exception as error:
        print(f"AI analysis failed: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()


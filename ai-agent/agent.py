
from openai import OpenAI
from pathlib import Path
import json
import os
import re
import sys

MODEL = "openai/gpt-oss-120b"

LOG_DIR = Path("failure-logs")
REPORT_FILE = Path("ai-agent/report.md")
PLAN_FILE = Path("ai-agent/remediation.json")

MAX_TOTAL_CHARS = 12000
MAX_FILE_CHARS = 5000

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
    for pattern, priority in PRIORITY.items():
        if path.name == pattern or path.name.startswith(pattern):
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

        content = content[-min(MAX_FILE_CHARS, remaining):]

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

- Application: Spring Boot BankApp.
- CI: GitHub Actions, Maven, Java 17.
- Image build: Docker Buildx.
- Registry: GitHub Container Registry.
- Deployment: Ubuntu EC2 over SSH.
- Runtime: Docker.
- Docker network: bankapp.
- Existing application container: bankapp.
- Candidate container: bankapp-candidate.
- Application container port: 8080.
- Existing EC2 host port: 8081.
- Environment file: /home/ubuntu/bankapp.env.

INVESTIGATION RULES:

1. Analyze every supplied diagnostic file.
2. Identify the exact failed command and error.
3. Separate confirmed facts from possible causes.
4. Never invent evidence.
5. Do not suggest Kubernetes or ECS.
6. Never execute commands or modify infrastructure.
7. Never recommend blindly stopping containers.
8. Require human approval for every remediation.

Write a practical Markdown incident report containing:

1. Failure Summary
2. Failed Pipeline Stage
3. Confirmed Root Cause
4. Exact Log Evidence
5. Why the Failure Occurred
6. Recommended Fix
7. Validation Steps
8. Human Approval Required

The report is advisory. It does not authorize any infrastructure changes.
"""
            },
            {
                "role": "user",
                "content": "Investigate these CI/CD diagnostics:\n\n" + logs
            }
        ],
    )

    return response.choices[0].message.content


def create_remediation_plan(logs):
    """
    Deterministic allowlist:
    The LLM cannot choose shell commands or arbitrary actions.
    Only explicitly supported failure signatures produce an action.
    """

    port_conflict = re.search(
        r"Bind for 0\.0\.0\.0:8081 failed: port is already allocated",
        logs,
        re.IGNORECASE
    )

    if port_conflict:
        return {
            "schema_version": 1,
            "status": "approval_required",
            "failure_stage": "ec2_deployment",
            "detected_issue": "host_port_8081_already_allocated",
            "action": "deploy_candidate_on_alternate_port",
            "candidate_host_port": 8082,
            "human_approval_required": True,
            "evidence": (
                "Docker reported: Bind for 0.0.0.0:8081 failed: "
                "port is already allocated."
            ),
            "safety_checks": [
                "Verify host port 8082 is available on EC2.",
                "Keep the existing bankapp container running during candidate validation.",
                "Validate the candidate before replacing the existing application.",
                "Do not modify the MySQL container or its data."
            ]
        }

    return {
        "schema_version": 1,
        "status": "manual_investigation_required",
        "failure_stage": "unknown_or_unsupported",
        "detected_issue": "no_allowlisted_remediation_matched",
        "action": "manual_investigation_required",
        "human_approval_required": True,
        "evidence": "No supported failure signature was detected.",
        "safety_checks": [
            "Review the AI incident report.",
            "Investigate the failure manually.",
            "Do not execute automatic infrastructure changes."
        ]
    }


def main():
    try:
        logs = collect_logs()

        report = analyze_failure(logs)
        plan = create_remediation_plan(logs)

        REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)

        REPORT_FILE.write_text(report, encoding="utf-8")

        PLAN_FILE.write_text(
            json.dumps(plan, indent=2),
            encoding="utf-8"
        )

        print("\nAI failure analysis completed.")
        print(f"Report saved to: {REPORT_FILE}")
        print(f"Remediation plan saved to: {PLAN_FILE}")
        print(f"Proposed action: {plan['action']}")
        print(f"Plan status: {plan['status']}")

    except Exception as error:
        print(f"AI analysis failed: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()


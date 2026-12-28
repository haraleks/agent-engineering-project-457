"""Публикация сверяется с самим GitHub. Только чтение публичного API, токен не нужен."""

from typing import Any

import httpx2

API = "https://api.github.com"


def fetch(path: str) -> dict[str, Any] | None:
    headers = {"accept": "application/vnd.github+json", "user-agent": "incident-evals"}
    response = httpx2.get(f"{API}{path}", headers=headers, timeout=20)
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        # Лимит запросов или сбой GitHub ничего не говорят о публикации.
        raise RuntimeError(f"GitHub ответил {response.status_code} на {path}")
    return response.json()


def snapshot(run: dict[str, Any], repository: str) -> dict[str, Any]:
    """Состояние issue, PR, коммита и CI. Сохраняется рядом с результатом."""
    record, root = run["publication"], f"/repos/{repository}"
    issue = fetch(f"{root}/issues/{record['issueNumber']}") or {}
    pull = fetch(f"{root}/pulls/{record['prNumber']}") or {}
    commit = fetch(f"{root}/git/commits/{record['commitSha']}") or {}
    checks = fetch(f"{root}/commits/{record['commitSha']}/check-runs") or {}
    return {
        "repository": repository,
        "issue": {
            "exists": bool(issue) and "pull_request" not in issue,
            "mentionsIncident": run["incidentKey"] in f"{issue.get('title')}{issue.get('body')}",
        },
        "pull": {
            "repository": pull.get("base", {}).get("repo", {}).get("full_name"),
            "headSha": pull.get("head", {}).get("sha"),
            "state": pull.get("state"),
        },
        "treeSha": commit.get("tree", {}).get("sha"),
        "checks": {
            item["name"]: item["conclusion"] or item["status"]
            for item in checks.get("check_runs", [])
        },
    }


def compare(run: dict[str, Any], found: dict[str, Any]) -> dict[str, list[str]]:
    """Причины отказа для признака publication."""
    problems = []
    if not found["issue"]["exists"] or not found["issue"]["mentionsIncident"]:
        problems.append("GitHub: нет issue этого инцидента")
    if (found["pull"]["repository"] or "").casefold() != found["repository"].casefold():
        problems.append("GitHub: нет PR в этом репозитории")
    if found["pull"]["headSha"] != run.get("commitSha"):
        problems.append("GitHub: PR указывает на другой коммит")
    if found["treeSha"] != run.get("treeSha"):
        problems.append("GitHub: в коммите другое дерево")
    results = found["checks"]
    if results.get("check") != "success" or set(results.values()) - {"success", "skipped"}:
        problems.append("GitHub: CI не прошёл")
    return {"publication": problems} if problems else {}

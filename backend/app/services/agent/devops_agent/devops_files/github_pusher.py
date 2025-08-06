from ruamel.yaml import YAML
from ruamel.yaml.scanner import ScannerError
from ruamel.yaml.parser import ParserError
import re
import os
from github import Github
from github.GithubException import GithubException, UnknownObjectException


def clean_yaml_fences(yaml_string: str) -> str:
    yaml_string = yaml_string.strip()
    yaml_string = re.sub(r"^```(?:ya?ml)?\s*", "", yaml_string, flags=re.IGNORECASE)
    yaml_string = re.sub(r"\s*```$", "", yaml_string)
    return yaml_string.strip()


def extract_yaml_block(markdown: str) -> str:
    match = re.search(r"```(?:ya?ml)?\s*\n(.*?)\n```", markdown, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else markdown.strip()


def fix_yaml_content(raw_yaml: str) -> str:
    raw_yaml = clean_yaml_fences(raw_yaml)
    raw_yaml = raw_yaml.replace("true:", "on:")
    raw_yaml = re.sub(r"^\s*-\s+name:", "- name:", raw_yaml, flags=re.MULTILINE)

    yaml_parser = YAML()
    yaml_parser.indent(mapping=2, sequence=4, offset=2)
    yaml_parser.preserve_quotes = True

    try:
        data = yaml_parser.load(raw_yaml)
        if isinstance(data, dict) and "jobs" in data:
            for job in data["jobs"].values():
                for step in job.get("steps", []):
                    if isinstance(step, dict) and step.get("uses", "").startswith("actions/setup-java@"):
                        step.setdefault("with", {})
                        step["with"].setdefault("distribution", "temurin")
        from io import StringIO
        output = StringIO()
        yaml_parser.dump(data, output)
        return output.getvalue()

    except (ScannerError, ParserError) as e:
        print(f"❌ YAML structure/parse error: {e}")
        return raw_yaml

    except Exception as e:
        print(f"⚠ Unexpected error during YAML fix: {e}")
        return raw_yaml


def push_to_github(state):
    def get_config(attr: str, default: str = None) -> str:
        return getattr(state, attr, None) or os.getenv(attr.upper()) or default

    def log(message: str):
        print(message)
        state.logs.append(message)

    token = get_config("gh_token")
    if not token:
        raise ValueError("GitHub token not found in environment or state")

    repo_name = get_config("gh_repo", "your-org/your-repo")
    file_path = get_config("gh_file_path", ".github/workflows/generated_pipeline.yml")
    branch = get_config("gh_branch", "main")
    commit_msg = get_config("gh_commit_msg", "Add GitHub Actions workflow")

    raw_content = state.Devops_output or state.output
    if not raw_content:
        raise ValueError("No workflow content found in Devops_output or output")

    if "```" in raw_content:
        raw_content = extract_yaml_block(raw_content)

    workflow_content = fix_yaml_content(raw_content)
    workflow_content = workflow_content.encode("utf-8", "ignore").decode("utf-8")
    print("🔍 Final cleaned YAML content:\n", workflow_content)

    local_file_path = os.path.join(os.getcwd(), file_path)
    os.makedirs(os.path.dirname(local_file_path), exist_ok=True)
    with open(local_file_path, "w", encoding="utf-8") as f:
        f.write(workflow_content)
    log(f"📁 Local file updated at {local_file_path}")

    try:
        github_client = Github(token)
        repo = github_client.get_repo(repo_name)
        try:
            contents = repo.get_contents(file_path, ref=branch)
            repo.update_file(contents.path, commit_msg, workflow_content, contents.sha, branch=branch)
            log(f"✅ GitHub Actions workflow updated in {repo_name} on branch {branch}")
        except UnknownObjectException:
            repo.create_file(file_path, commit_msg, workflow_content, branch=branch)
            log(f"✅ GitHub Actions workflow created in {repo_name} on branch {branch}")
        state.github_status = "success"

    except GithubException as e:
        error_msg = f"❌ GitHub push failed: {e.data.get('message', str(e))}"
        log(error_msg)
        state.github_status = "failure"
        raise

    return state

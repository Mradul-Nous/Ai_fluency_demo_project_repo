import os
import re
import subprocess
import json
from anthropic import Anthropic

client = Anthropic()
REPO_PATH = os.getcwd()


def extract_text_from_response(response):
    """
    Extract text from Sonnet 5 responses.
    Ignores ThinkingBlocks.
    """
    text = ""

    for block in response.content:
        if getattr(block, "type", None) == "text":
            text += block.text

    if not text:
        raise Exception("No text block found in Claude response.")

    return text


def get_issue(repo, issue_number):
    """Fetch issue details using GitHub CLI"""
    result = subprocess.run(
        ["gh", "issue", "view", str(issue_number), "--repo", repo, "--json",
         "title,body,labels,comments"],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh issue view failed: {result.stderr.strip()}")

    if not result.stdout:
        raise RuntimeError("gh issue view returned empty output")

    return json.loads(result.stdout)


def get_repo_structure():
    """Get repository file structure (cross-platform)."""
    files = []

    for root, dirs, filenames in os.walk(REPO_PATH):
        dirs[:] = [
            d for d in dirs
            if d not in [".git", "node_modules", "venv", "__pycache__"]
        ]

        for filename in filenames:
            files.append(os.path.relpath(os.path.join(root, filename), REPO_PATH))

    return "\n".join(files)


def read_file(filepath):
    """Read a file's contents"""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return f"File not found: {filepath}"


def write_file(filepath, content):
    """Write content to a file"""
    directory = os.path.dirname(filepath)

    if directory:
        os.makedirs(directory, exist_ok=True)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    return f"Written to {filepath}"


def run_command(command, check=True):
    """Run a shell command and return output.

    If check=True (default), raises RuntimeError on a non-zero return code
    instead of silently continuing to the next command.
    """
    result = subprocess.run(
        command, shell=True, capture_output=True, text=True, cwd=REPO_PATH
    )
    output = f"stdout: {result.stdout}\nstderr: {result.stderr}\nreturncode: {result.returncode}"

    if check and result.returncode != 0:
        raise RuntimeError(f"Command failed: {command}\n{output}")

    return output


def ensure_repo_cloned(repo):
    """Make sure REPO_PATH points at a local clone of `repo`.

    If the current working directory is already a git repo, use it as-is.
    Otherwise clone `repo` into a subdirectory (reusing it if already cloned)
    and point REPO_PATH there.
    """
    global REPO_PATH

    check = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        capture_output=True, text=True, cwd=REPO_PATH
    )

    if check.returncode == 0 and check.stdout.strip() == "true":
        print(f"   Using existing git repo at {REPO_PATH}")
        return

    clone_dir = os.path.join(REPO_PATH, repo.split("/")[-1])

    if os.path.isdir(os.path.join(clone_dir, ".git")):
        print(f"   Found existing clone at {clone_dir}")
        REPO_PATH = clone_dir
        return

    print(f"   '{REPO_PATH}' is not a git repo. Cloning {repo} into {clone_dir}...")
    clone_result = subprocess.run(
        ["gh", "repo", "clone", repo, clone_dir],
        capture_output=True, text=True
    )

    if clone_result.returncode != 0:
        raise RuntimeError(f"Failed to clone {repo}: {clone_result.stderr.strip()}")

    REPO_PATH = clone_dir


def create_branch_and_pr(repo, issue_number, branch_name, title, body):
    """Create a branch, commit changes, and open a PR"""
    commands = [
        f"git checkout -B {branch_name}",
        "git add -A",
        f'git commit -m "fix: {title}"',
        f"git push origin {branch_name}",
    ]

    for cmd in commands:
        result = run_command(cmd)  # raises RuntimeError and stops here on failure
        print(f"  {cmd}: {result}")

    # Open PR using GitHub CLI
    pr_result = subprocess.run(
        ["gh", "pr", "create", "--repo", repo,
         "--title", title, "--body", body,
         "--head", branch_name],
        capture_output=True, text=True
    )

    if pr_result.returncode != 0:
        raise RuntimeError(f"gh pr create failed: {pr_result.stderr.strip()}")

    return pr_result.stdout


def solve_issue(repo, issue_number):
    """Main workflow: read issue, understand code, fix it, open PR"""

    print(f"\n1. Fetching issue #{issue_number}...")
    issue = get_issue(repo, issue_number)
    print(f"   Title: {issue['title']}")

    print("\n2. Making sure we have a local clone of the repo...")
    ensure_repo_cloned(repo)

    print("\n3. Reading repo structure...")
    structure = get_repo_structure()

    print("\n4. Analyzing the issue and planning the fix...")

    # Send to Claude for analysis and fix
    messages = [
        {
            "role": "user",
            "content": f"""You are an expert software engineer. Here's a GitHub issue to fix.

ISSUE:
Title: {issue['title']}
Body: {issue['body']}

REPO STRUCTURE:
{structure}

Your job:
1. Identify which files need to change
2. Explain your approach in 2-3 sentences
3. List the exact files to read before making changes

Respond with JSON:
{{
    "approach": "your approach in 2-3 sentences",
    "files_to_read": ["path/to/file1.py", "path/to/file2.py"]
}}"""
        }
    ]

    response = client.messages.create(
        model="claude-sonnet-5",
        max_tokens=2000,
        messages=messages
    )

    plan_text = extract_text_from_response(response)

    try:
        plan = json.loads(plan_text)
    except json.JSONDecodeError:
        json_match = re.search(r'\{.*\}', plan_text, re.DOTALL)

        if json_match:
            plan = json.loads(json_match.group())
        else:
            print("Could not parse plan.")
            print(plan_text)
            return

    print(f"   Approach: {plan['approach']}")
    print(f"   Files to read: {plan['files_to_read']}")

    # Read the relevant files
    print("\n5. Reading relevant files...")
    file_contents = {}
    for filepath in plan['files_to_read']:
        content = read_file(filepath)
        file_contents[filepath] = content
        print(f"   Read: {filepath}")

    # Generate the fix
    print("\n6. Generating the fix...")
    files_context = "\n\n".join(
        [f"--- {path} ---\n{content}" for path, content in file_contents.items()]
    )

    fix_messages = [
        {
            "role": "user",
            "content": f"""You are fixing this GitHub issue:

Title: {issue['title']}
Body: {issue['body']}

Your approach: {plan['approach']}

Here are the current file contents:

{files_context}

Modify only the necessary files.

Keep unrelated code unchanged.

Return ONLY valid JSON.

Do not wrap the JSON in markdown.

Do not explain anything.

Respond exactly in this format:

{{
    "changes": [
        {{
            "path": "path/to/file.py",
            "content": "complete updated file"
        }}
    ],
    "pr_description": "description"
}}
            """
        }
    ]

    fix_response = client.messages.create(
        model="claude-sonnet-5",
        max_tokens=4000,
        messages=fix_messages
    )

    fix_text = extract_text_from_response(fix_response)

    try:
        fix = json.loads(fix_text)
    except json.JSONDecodeError:
        json_match = re.search(r'\{.*\}', fix_text, re.DOTALL)

        if json_match:
            fix = json.loads(json_match.group())
        else:
            print("Could not parse fix.")
            print(fix_text)
            return

    # Apply the changes
    print("\n7. Applying changes...")
    for change in fix['changes']:
        write_file(change['path'], change['content'])
        print(f"   Updated: {change['path']}")

    # Create branch and PR
    branch_name = f"fix/issue-{issue_number}"
    print(f"\n8. Creating branch '{branch_name}' and opening PR...")

    pr_url = create_branch_and_pr(
        repo, issue_number, branch_name,
        f"Fix #{issue_number}: {issue['title']}",
        fix['pr_description']
    )
    print(f"\n   PR created: {pr_url}")
    print("\nDone.")


if __name__ == "__main__":
    repo = input("GitHub repo (e.g. username/repo-name): ")
    issue_number = input("Issue number to fix: ")
    solve_issue(repo, int(issue_number))
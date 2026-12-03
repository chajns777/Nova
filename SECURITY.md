# Security Policy

Security is a priority for **Nova**. Because Nova runs locally alongside Ollama and has the ability to process local files, fetch web content, and execute dynamically generated Python skills, we take potential vulnerabilities seriously and appreciate responsible disclosure from the community.

---

## Supported Versions

Security fixes and patches are applied exclusively to the `main` branch. Older commits, forks, or unmaintained branches do not receive backported security updates. Users are encouraged to pull the latest changes from `main` regularly.

| Version | Supported |
| ------- | --------- |
| `main`  | Yes       |
| Older commits / tags | No |

---

## Reporting a Vulnerability

Please do **not** report security vulnerabilities in public GitHub issues, pull requests, or discussions. Publicly disclosing a vulnerability before a fix is available can put Nova users at risk.

Instead, please use **GitHub Security Advisories** (private vulnerability reporting) on this repository to submit your report privately.

### What to Include in Your Report

To help us investigate and resolve the issue quickly, please provide as much of the following information as possible:

- **Summary & Affected Component:** A clear description of the vulnerability and where it occurs (e.g., self-learning skills validation, local web server, file/media ingestion, web research, or ChatSorter integration).
- **Reproduction Steps:** Detailed steps to reproduce the issue, including any relevant configuration settings, sample inputs, or a minimal proof of concept (PoC).
- **Potential Impact:** An explanation of what an attacker could achieve (such as arbitrary code execution, local file disclosure, privilege escalation, or unintended data exfiltration).
- **Environment Details:** Your operating system, Python version, Ollama version, and the commit hash of Nova you tested against.
- **Suggested Fix (Optional):** If you have a recommendation for how to remediate the issue, feel free to include it.

### What to Expect

- **Acknowledgment:** You can expect an initial acknowledgment of your report within a few days.
- **Investigation & Updates:** We will evaluate the report, determine its severity and scope, and keep you updated as we work on a fix.
- **Coordinated Disclosure:** Once a patch is ready and merged into `main`, we will coordinate with you on publishing the security advisory and crediting you for the discovery (unless you prefer to remain anonymous).

---

## Security Considerations for Nova

Nova is designed as a local-first assistant powered by Ollama. Because it bridges an LLM with local system capabilities and external data sources, the following areas are actively considered **in scope** for security reports:

### 1. Self-Learning Skills & Code Execution
Nova can dynamically generate and execute Python skills. To limit risk, skills are subject to safety allow-lists and validation checks.
- **In Scope:** Any bypass of the skill safety allow-list, AST/static validation checks, or sandboxing mechanisms that allows unintended system commands, arbitrary file access, or unauthorized network requests.

### 2. Local Web Server & API
Nova exposes a local server for interaction and integrations.
- **In Scope:** Unauthorized local API access, cross-site scripting (XSS), cross-site request forgery (CSRF), path traversal, or injection vulnerabilities in server endpoints.

### 3. File & Media Ingestion
Nova processes user-provided files and media locally.
- **In Scope:** Unsafe parsing of files or media that leads to arbitrary code execution, path traversal outside intended directories, or denial of service via malformed inputs.

### 4. Web Research & External Content
Nova can retrieve and process external web pages and API responses.
- **In Scope:** Server-Side Request Forgery (SSRF) targeting sensitive local services, unsafe deserialization, or improper handling of untrusted external responses that compromises the host system.

### 5. ChatSorter & Optional Integrations
Nova supports optional integrations such as ChatSorter memory.
- **In Scope:** Unsafe handling of data exchanged with external or local integrations that leads to code execution, memory corruption, or unauthorized data leakage.

### 6. Local Storage & Data Privacy
Conversation history, memory (`memory.json`), and configuration (`config.json`) are stored locally on the user's machine.
- **In Scope:** Vulnerabilities that allow unauthorized reading, tampering, or exfiltration of these local files by external actors or untrusted inputs.

---

## Best Practices for Users

While we work to keep Nova secure by default, running an AI assistant with local capabilities requires sensible operational habits:

- **Keep the Server Local:** Only bind Nova's local web server to `localhost` (`127.0.0.1`). Do not expose it directly to public or untrusted networks without proper authentication and a reverse proxy.
- **Protect Local Data:** Never commit `memory.json`, `config.json`, or any files containing personal data, API keys, or secrets to a public repository.
- **Review Generated & Third-Party Skills:** Periodically review dynamically generated skills and avoid loading untrusted third-party skill files from unverified sources.
- **Keep Dependencies Updated:** Regularly update Nova (`main`), Python packages, and Ollama to ensure you have the latest security patches.

---

## Out of Scope

To keep our security triage focused on actionable vulnerabilities in Nova's codebase, the following are generally considered **out of scope**:

- **Underlying LLM Behavior:** General model hallucinations, inaccurate outputs, or prompt injection/susceptibility inherent to the underlying Ollama model (unless it directly bypasses a Nova code-level security boundary).
- **User Misconfiguration:** Security issues resulting from intentionally exposing the local server to untrusted networks, disabling built-in safety checks, or manually running untrusted third-party code/skills.
- **Upstream Dependencies:** Vulnerabilities belonging strictly to upstream dependencies (such as Ollama, Python itself, or third-party libraries) unless they are specifically triggered through an unsafe usage pattern in Nova.
- **Physical Access:** Attacks requiring direct physical access or existing administrative/root privileges on the host machine.

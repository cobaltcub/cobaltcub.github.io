# Letting an AI agent drive Process Monitor

*One UAC prompt per boot, and your AI agent can run Procmon end to end.*

## The short version, for non-technical readers

Process Monitor is Microsoft's free tool that records everything a program does on Windows: every file it opens, every registry key it touches, every network connection. I do security research and I wanted my AI coding assistant to be able to run Procmon by itself, but I couldn't find a good open-source way to make that happen. So I decided to built this, here you type your password once per reboot, and after that the AI can record a program's behavior, export the results, and hunt for suspicious patterns on its own. The AI never gets admin rights at any point.

## Why I built it

I do most of my research with OpenCode, It can run shell commands, edit files, and reason about what it sees. That covers a lot, but a huge amount of Windows research starts with a Procmon capture. If I want to know whether an installer drops a DLL somewhere it shouldn't, or whether a binary is a DLL hijack candidate, the answer is in Procmon.

Procmon has a command line, so in theory I could just tell the agent to run it. In practice it fights you the whole way, and I couldn't find an open-source MCP server that handled it properly. So I wrote one: [ProcmonMCP](https://github.com/cobaltcub/ProcmonMCP).

## The problem: elevation

Procmon is hard to script for one main reason. Its kernel driver requires an elevated process, and the MCP server spawned by the agent inherits the agent's own integrity level. My agent runs at Medium integrity (a normal non-admin process), so the MCP server does too. It can launch `Procmon64.exe` just fine, but the driver load fails and you get nothing.

Running the MCP server itself as admin makes things worse, not better. Then the LLM effectively holds an admin shell, and I really don't want an autonomous process with that kind of power.

## How it works

So I split the job into two processes:

```
┌──────────────────────────┐    HTTP 127.0.0.1 + bearer token
│ MCP client (Medium)      │    ┌──────────────────────────────┐
│  └─ procmon-mcp (Medium) │───▶│ daemon (High)                │
│      stdio MCP server    │    │  └─ Procmon64.exe + driver   │
└──────────────────────────┘    └──────────────────────────────┘
```

The daemon is the only elevated piece. You start it once per boot (a `.bat` launcher, or an opt-in logon task), and it owns Procmon completely: start, stop, export.

The MCP server runs at the agent's normal integrity level. All it does is validate requests and forward them to the daemon over loopback, authenticated with a bearer token. No admin shell, no custom service, no driver of my own.

One UAC prompt per boot, and after that the agent can run the whole loop by itself: start a capture, exercise the target with its own shell, stop, export to CSV, query, rank candidates.

## The tools

Eight tools, built around a state machine where a capture is idle, capturing, or stopped:

| Tool | What it does |
|---|---|
| `procmon_status` | Current state, active preset, disk usage. Call this first. |
| `procmon_start` | Begin a capture with a filter preset and a backing file name. |
| `procmon_stop` | Terminate the capture. |
| `procmon_save` | Export the stopped capture as CSV, XML, or a `.pml` copy. |
| `procmon_query` | Filter the saved CSV by process, path, operation, or result. Paged, up to 5000 rows at a time. |
| `procmon_analyze` | Rank suspicious patterns into a candidate list. |
| `procmon_set_filter` | Change the preset for the next capture. |
| `procmon_cleanup` | Delete old captures, keeping the N newest. Dry run by default. |

`procmon_analyze` is the interesting one. It reads through the capture and ranks missing DLL and EXE loads, denied writes, and writes to persistence or system paths. The output is a list of candidates with a process, path, hit count, and reasons, and the agent can work through it.

Every tool returns the same envelope: `ok` plus data, or an error with a code, message, and hint. That sounds boring, but it matters a lot when the caller is an LLM. When an export would be over 200 MB, the agent gets `EXPORT_TOO_LARGE` with a hint instead of a truncated mystery, and it can actually recover.

## Filters

Writing Procmon filters from memory is fiddly, and an LLM doing it tends to produce garbage. So the server ships three presets instead, plus `none` if you genuinely want everything:

- `hijack-privesc` (the default): NOT FOUND and DENIED results on .dll and .exe paths. For DLL hijack and privilege escalation triage.
- `installer`: file writes by msiexec and setup processes. For installer and update flows.
- `dll-planting`: Load Image events on .dll paths that weren't found. For phantom DLL loads.

The presets are `.pmc` files generated locally, with a SHA-256 manifest, and there is no upload endpoint. The agent can only pick from filters already on disk. Filtered events also stay in the `.pml` unless you explicitly ask to drop them, so a bad preset doesn't destroy data.

## The security side

Since the whole reason this exists is to hand Procmon to an autonomous agent, I spent more time hardening the daemon than on anything else in the codebase:

- The daemon binds to 127.0.0.1 only. No host override, no CORS, no auth-off mode.
- A 256-bit token is generated per boot and stored in AppData with user-only ACLs. Comparisons use `timingSafeEqual`, and a missing or wrong token gets a 401.
- Procmon is spawned with an argument array against a fixed allowlist of binaries and flags. No shell strings anywhere.
- Capture names are bare filenames validated with a regex and resolved inside the capture directory. Nothing can point the daemon at another path.
- Both sides validate input with the same zod schemas from a shared package.
- Backing files are capped by `PROCMON_MAX_BACKING_MB` (2 GB by default) and the daemon refuses to start with less than 512 MB free.

If you forget to elevate it, the daemon exits with `NOT_ELEVATED` instead of limping along half broken.

## What a session looks like

With OpenCode I just say something like "capture this installer and look for hijack candidates". The agent calls `procmon_status` to confirm the daemon is up, starts a capture with the `installer` preset, runs the installer through its own shell, stops, saves a CSV, then runs analyze. Top of the ranked list might be:

```text
vulnapp.exe  C:\Program Files\Acme\helper.dll  2x  missing-binary, system-path
```

From there it can run `procmon_query` with `pathContains: "helper.dll"` to pull the raw events and see exactly what happened.

One thing I decided early: analyze returns leads, not findings. A missing DLL in a system path is where I start checking directory ACLs, not where a vulnerability report ends. The tool output says so, and the agent's summary says so too.

## Where it stands

v0.1.0, MIT licensed, Windows 10 and 11, Node 22 or newer. There's an 11-test unit suite, an end-to-end script (`scripts/E2E-Capture.ps1`) that I've run against Procmon 4.01, and separate load tests for the three presets.

Right now only CSV is queryable. XML export works, but you can't query it yet, and live tailing of the `.pml` is on the roadmap.

The code is a small monorepo: `packages/daemon`, `packages/mcp`, `packages/shared`, plus `presets`, `scripts`, `tests`, and `docs`. Adding a tool touches four places: a schema, a daemon handler, the tool description, and a test. I like that ratio.

Setup docs and sample client configs for OpenCode, Claude Desktop, and VS Code are in the repo: [github.com/cobaltcub/ProcmonMCP](https://github.com/cobaltcub/ProcmonMCP).

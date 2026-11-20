# Diagrams

<!-- Generated from the diagrams in this repository's pages by a script kept in the private repository; do not edit by hand. -->

Every Mermaid diagram in this repository's published pages, in one place: 61 diagrams from 49 pages, grouped by the page each comes from. Each heading links to the section of that page the diagram belongs to. GitHub draws the diagrams on this page.

This page is generated from the Mermaid blocks in the pages by a script kept in the private repository: change a diagram in its own page, not here.

## [README.md](../README.md)

### [Claude Agentic Runtime](../README.md#claude-agentic-runtime)

```mermaid
flowchart LR
    OP["the operator"] -->|"a queue of tickets"| CO["the coordinator session"]
    CO -->|"one lane per ticket"| LANE["a lane: its own worktree<br/>and Claude Code session"]
    LANE --> IM["the implementer agent<br/>writes and commits"]
    IM --> REV["every commit reviewed<br/>Codex, or a Claude stand-in"]
    REV -->|"clean"| PR["pull request<br/>into the working branch"]
    PR --> REL["a release, on the operator's yes"]
    GATES["the gate chain: hooks on every<br/>git command and agent dispatch"] -.->|"blocks mistakes"| IM
    BOOKS["the written rules and<br/>the decision log"] -.->|"read before acting"| CO
    BOOKS -.-> LANE
```

## [docs/ARCHITECTURE.md](ARCHITECTURE.md)

### [The Bash gate chain](ARCHITECTURE.md#the-bash-gate-chain)

```mermaid
sequenceDiagram
    participant C as Claude Code
    participant B as bash_gate.sh
    participant D as pretooluse_bash.py
    participant G as gates 1, 1b, 1c, 2, 5, 5b
    participant S as state dirs and git
    participant O as gate 6 churn_tracker
    C->>B: Bash tool call (JSON on stdin)
    alt kill switch set, or no git or gcloud or gh token in the payload
        B-->>C: exit 0, Python never starts
    else
        B->>D: payload
        D->>G: 1, 1b, 1c, 2 read the command text only
        D->>S: 3 reads the git index, needs a pathspec
        D->>S: 3b looks up the digest of git diff HEAD for those paths in the review ledger
        D->>S: 3c checks .pre-commit-config.yaml for edits
        D->>S: 4 claims the paths and the repo commit slot, polls up to a bounded wait
        D->>G: 5 gh issue close, 5b adding to a protected board
        D->>O: 6 records the commit, observer only, cannot block
        D->>S: on a block only: would-block row to .enforcement/log.jsonl, in both modes
        D-->>C: no block: silent allow. Block: deny JSON if enforcing, else allow
    end
    Note over D,G: First block wins and later gates do not run.<br/>Fail-open and fail-closed cases are in the table below.
```

### [Dispatch graph](ARCHITECTURE.md#dispatch-graph)

```mermaid
flowchart LR
    S["Top-level session (orchestrator)"]
    J["schedules/run_oversight_job.sh: one headless session per job"]
    S -->|"build, test, commit"| DEV["explore, implement, test-writer, test-runner, ci-monitor, git-ops, design-reviewer, browser-ops"]
    S -->|"before building"| PR["plan-reviewer"]
    S -->|"before commit"| REV["code-reviewer, or trust-architect on trust-surface paths"]
    S -->|"by name"| SEATS["dispatch-only seats: code-quality, admin-portal, observability, devops, cost, research-scout, market-analyst"]
    S -->|"mission"| MD["marketing-director"]
    S -->|"mission"| VD["venture-director"]
    MD --> GTM["GTM bench, support seats, browser-ops, research-scout"]
    VD --> VEN["capital-and-exit, bizdev-outbound, partner-recruiter, market-analyst, pricing-economist, cost-strategist, research-scout, gtm-checker"]
    J -->|"daily"| SEN["sentinel, consistency-auditor"]
    J -->|"weekly"| LD["launch-director"]
    J -->|"audits and walkthroughs"| AUD["product-qa, design-reviewer, test-architect, trust-architect, agentic-systems-architect"]
    J -->|"THE ISSUE WHEEL"| WH["board-steward, implement, test-writer, plan-reviewer, code-reviewer or trust-architect"]
```

## [docs/accounts-and-sessions/README.md](accounts-and-sessions/README.md)

### [The big picture](accounts-and-sessions/README.md#the-big-picture)

```mermaid
flowchart TB
    subgraph Accounts["Accounts"]
        A1["Account 1"] --- A2["Account 2"] --- A3["Account n"]
    end
    subgraph Mac["The Mac"]
        D["~/.claude<br/>(the folder every VS Code tab uses)"]
        F["~/.claude-acct-&lt;label&gt;<br/>(one folder per account)"]
        V["VS Code tabs:<br/>one Claude Code session per lane"]
        W["Remote Control watch<br/>(hook + timer)"]
        C["Chrome: one profile per account,<br/>Claude in Chrome signed in to it"]
    end
    P["Phone / claude.ai"]
    TB["Token Bank<br/>(usage per account, Use next)"]

    Accounts -->|sign in| D
    Accounts -->|sign in| F
    F -->|usage sweep| TB
    D --> V
    V -->|Remote Control| P
    W -->|reconnect, rename| V
    W -->|open the account's profile| C
    C -->|rename phone titles| P
```

## [docs/accounts-and-sessions/account-folders-and-sign-in.md](accounts-and-sessions/account-folders-and-sign-in.md)

### [Why a folder per account](accounts-and-sessions/account-folders-and-sign-in.md#why-a-folder-per-account)

```mermaid
flowchart LR
    M["~/.claude<br/>(settings, agents, hooks,<br/>skills, plugins, CLAUDE.md)"]
    F1["~/.claude-acct-4"] -->|links| M
    F2["~/.claude-acct-5"] -->|links| M
    F3["~/.claude-acct-info"] -->|links| M
    F1 -.own sign-in and history.- F1
```

### [Signing a folder in without pasting a code](accounts-and-sessions/account-folders-and-sign-in.md#signing-a-folder-in-without-pasting-a-code)

```mermaid
sequenceDiagram
    participant You
    participant CLI as claude auth login<br/>(waiting)
    participant Chrome as Chrome profile<br/>of that account
    participant Site as claude.ai
    CLI->>You: URL written to a file (via BROWSER)
    You->>Chrome: open the URL in the account's own profile
    Chrome->>Site: Authorize
    Site->>CLI: answer sent to the localhost callback
    CLI-->>You: signed in, nothing pasted back
```

## [docs/accounts-and-sessions/check-bypass-guard.md](accounts-and-sessions/check-bypass-guard.md)

### [What it refuses](accounts-and-sessions/check-bypass-guard.md#what-it-refuses)

```mermaid
flowchart TD
    C[Agent's tool call] --> N{"Names a switch, --no-verify<br/>or core.hooksPath?"}
    N -- no --> OK[Allowed]
    N -- yes --> R{"Only reads or searches for it?<br/>(grep, cat, git log, ...)"}
    R -- yes --> OK
    R -- no --> P{"Shell the guard can read?"}
    P -- no --> D["Refused (fails closed)"]
    P -- yes --> S{"Sets or exports it?<br/>(inline, export, env, wrapper,<br/>bash -c, eval, written to a file)"}
    S -- no --> OK
    S -- yes --> A{"A one-shot approval file<br/>for this exact command,<br/>made by the person, under 30 min old?"}
    A -- yes --> U[Runs once; approval consumed]
    A -- no --> D2["Refused: report it and ask the person"]
```

## [docs/accounts-and-sessions/claude-in-chrome-per-account.md](accounts-and-sessions/claude-in-chrome-per-account.md)

### [The setup](accounts-and-sessions/claude-in-chrome-per-account.md#the-setup)

```mermaid
flowchart LR
    subgraph Chrome
        P1["Profile A<br/>extension signed in to account 1"]
        P2["Profile B<br/>extension signed in to account 4"]
        P3["Profile C<br/>extension signed in to account 5"]
    end
    CC["Claude Code<br/>(signed in to account 5)"] -->|connects only to| P3
    M["chrome-profiles.json<br/>{account: profile folder}"] -->|on a switch: open| P3
```

## [docs/accounts-and-sessions/remote-control-watch.md](accounts-and-sessions/remote-control-watch.md)

### [The parts](accounts-and-sessions/remote-control-watch.md#the-parts)

```mermaid
flowchart LR
    subgraph Hook["rc-record.py (hook)"]
        H1["UserPromptSubmit"]
        H2["PostToolUse"]
        H3["Stop"]
    end
    R["~/.claude/sessions/&lt;pid&gt;.json<br/>(Claude Code's own registry:<br/>bridgeSessionId set = connected)"]
    S["state/remote-control/sessions.json"]
    T["rc-watch (timer, one copy,<br/>exits 10 min after the last session)"]
    X["rc-restore"]
    Hook -->|reads| R
    Hook -->|records| S
    Hook -->|starts if not running| T
    H3 -->|this session off or misnamed| X
    T -->|every minute: account change? rename?| X
    T -->|every 10 minutes: any session off?| X
```

### [Reconnecting without typing](accounts-and-sessions/remote-control-watch.md#reconnecting-without-typing)

```mermaid
sequenceDiagram
    participant R as rc-restore
    participant F as settings.json
    participant V as VS Code extension
    R->>F: remoteControlAtStartup: true → false (atomic replace)
    Note over R: then writes a "stranded" marker
    R->>R: wait 5 s
    R->>F: false → true (up to 5 tries)
    F-->>V: file changed
    V-->>V: every VS Code session reconnects
    R->>R: remove marker (or notify, and the next run repairs it)
```

## [docs/accounts-and-sessions/session-names.md](accounts-and-sessions/session-names.md)

### [1. Desktop names: the lane number](accounts-and-sessions/session-names.md#1-desktop-names-the-lane-number)

```mermaid
flowchart TD
    S[A live session] --> L{"Folder is a lane worktree?<br/>&lt;checkout&gt;/.claude/worktrees/&lt;key&gt;-&lt;n&gt;"}
    L -- no --> X[Never renamed]
    L -- yes --> A{"Lane finished?<br/>worktree gone, or session id<br/>listed in archived.json"}
    A -- yes --> NA["Wanted: &lt;n&gt; (archive)"]
    A -- no --> NN["Wanted: &lt;n&gt;"]
    NA --> H{Already named that?}
    NN --> H
    H -- yes --> Done[Nothing typed]
    H -- no --> W{"Showing a question?<br/>Busy in Terminal?<br/>Name held by another session?"}
    W -- yes --> Skip[Skipped; reason logged]
    W -- no --> T["/rename typed in a<br/>2-second pause in your typing"]
    T --> C{"Registry shows the new name<br/>within 20 seconds?"}
    C -- yes --> OK["Done; if the session was connected,<br/>the settings toggle reconnects it"]
    C -- no --> B["Try booked: at most 3 tries,<br/>30 minutes apart"]
```

### [3. Phone titles: a separate step](accounts-and-sessions/session-names.md#3-phone-titles-a-separate-step)

```mermaid
flowchart LR
    P["rc-title-plan"] --> L["title · claude.ai URL · branch hint · pid<br/>(one line per live session)"]
    L --> C["Claude in Chrome, in the Chrome profile<br/>signed in to the SAME account"]
    C --> E["open the URL → click the title<br/>(its button reads '..., rename session')"]
    E --> B["check the branch in the Environment panel<br/>matches the lane"]
    B --> T["select all, type the title, Enter"]
```

## [docs/accounts-and-sessions/switching-accounts.md](accounts-and-sessions/switching-accounts.md)

### [The switch, step by step](accounts-and-sessions/switching-accounts.md#the-switch-step-by-step)

```mermaid
sequenceDiagram
    participant W as rc-watch
    participant T as lane automation tick
    participant S as rc-auto switch-worker
    participant C as claude -p --chrome<br/>(target's own folder)
    participant B as Chrome profile<br/>of the target
    participant L as claude auth login<br/>(default folder)
    participant K as auto-book.json
    W->>T: each minute, after the account look
    T->>T: plan the switch: not halted, account in use spent at 99%, an account with room
    T->>S: start it detached, unless switch.lock is held
    S->>S: take switch.lock, walk the ranked accounts (at most 3, 30 minutes)
    loop each account until one switches or a halt
        S->>C: check: list the connected browsers
        opt no browser
            S->>B: open the mapped profile at claude.ai, wait 20 s
            S->>C: check once more
        end
        alt not exactly one browser
            S->>K: passed over, with the reason, then the next account
        else one browser
            S->>L: start it with BROWSER set to rc-capture-url
            L-->>S: authorize link in a private file, within 30 s
            S->>C: authorize prompt and link on stdin
            C->>B: new tab, click Authorize
            B-->>L: answer at the localhost callback
            S->>S: wait up to 90 s, then claude auth status on the default folder
            alt the default folder reports the target
                S->>K: switch.last, then one notification
            else anything else
                S->>K: switch.halt and switch.excluded for the target
            end
        end
    end
    S->>S: delete the link and output files, log to auto.jsonl
    W->>W: next tick, the account look sees the change and records switched_at
    W->>W: start rc-restore --reason account-change --and-rename
```

## [docs/accounts-and-sessions/vscode-only-sessions.md](accounts-and-sessions/vscode-only-sessions.md)

### [Starting, sending and resuming](accounts-and-sessions/vscode-only-sessions.md#starting-sending-and-resuming)

```mermaid
flowchart LR
    N["open 'vscode://anthropic.claude-code/open?prompt=&lt;url-encoded message&gt;'"] --> T[New VS Code tab,<br/>message typed in, not sent]
    T --> E["Press Enter<br/>(or a script presses Return)"]
    R["open 'vscode://anthropic.claude-code/open?session=&lt;session id&gt;'"] --> O[That session's tab,<br/>focused or reopened]
```

## [docs/agents/README.md](agents/README.md)

### [Dispatch map](agents/README.md#dispatch-map)

```mermaid
flowchart LR
  d_orchestrator["Orchestrating session"]
  d_scheduled_job["Scheduled job"]
  d_operator["Operator (by name or slash command)"]
  subgraph dept_dev["Development workflow"]
    a_browser_ops["browser-ops"]
    a_ci_monitor["ci-monitor"]
    a_code_reviewer["code-reviewer"]
    a_code_reviewer_standard["code-reviewer-standard"]
    a_design_reviewer["design-reviewer"]
    a_explore["explore"]
    a_git_ops["git-ops"]
    a_implement["implement"]
    a_plan_reviewer["plan-reviewer"]
    a_test_runner["test-runner"]
    a_test_writer["test-writer"]
  end
  subgraph dept_oversight["Oversight roster"]
    a_admin_portal_architect["admin-portal-architect"]
    a_agentic_systems_architect["agentic-systems-architect"]
    a_board_steward["board-steward"]
    a_code_quality_architect["code-quality-architect"]
    a_consistency_auditor["consistency-auditor"]
    a_cost_strategist["cost-strategist"]
    a_devops_architect["devops-architect"]
    a_launch_director["launch-director"]
    a_market_analyst["market-analyst"]
    a_observability_architect["observability-architect"]
    a_product_qa["product-qa"]
    a_research_scout["research-scout"]
    a_sentinel["sentinel"]
    a_test_architect["test-architect"]
    a_trust_architect["trust-architect"]
  end
  subgraph dept_marketing["Marketing (go-to-market) department"]
    a_brand_architect["brand-architect"]
    a_content_strategist["content-strategist"]
    a_conversion_architect["conversion-architect"]
    a_gtm_analyst["gtm-analyst"]
    a_gtm_checker["gtm-checker"]
    a_gtm_drafter["gtm-drafter"]
    a_local_presence_architect["local-presence-architect"]
    a_marketing_director["marketing-director"]
    a_marketing_domain_expert["marketing-domain-expert"]
    a_measurement_architect["measurement-architect"]
    a_paid_acquisition_strategist["paid-acquisition-strategist"]
    a_pricing_economist["pricing-economist"]
    a_revenue_ops_architect["revenue-ops-architect"]
    a_seo_architect["seo-architect"]
    a_social_media_strategist["social-media-strategist"]
    a_video_producer["video-producer"]
  end
  subgraph dept_venture["Venture department"]
    a_bizdev_outbound_strategist["bizdev-outbound-strategist"]
    a_capital_and_exit_strategist["capital-and-exit-strategist"]
    a_hiring_specialist["hiring-specialist"]
    a_partner_recruiter["partner-recruiter"]
    a_venture_director["venture-director"]
  end
  subgraph dept_domain["Domain specialists"]
    a_trading_strategist["trading-strategist"]
  end
  d_orchestrator -->|"11 agents"| dept_dev
  d_orchestrator -->|"13 agents"| dept_oversight
  d_scheduled_job -->|"1 agent"| dept_dev
  d_scheduled_job -->|"8 agents"| dept_oversight
  d_operator -->|"1 agent"| dept_marketing
  d_operator -->|"3 agents"| dept_venture
  d_operator -->|"1 agent"| dept_domain
  a_venture_director --> a_bizdev_outbound_strategist
  a_marketing_director --> a_brand_architect
  a_marketing_director --> a_browser_ops
  a_venture_director --> a_capital_and_exit_strategist
  a_marketing_director --> a_content_strategist
  a_marketing_director --> a_conversion_architect
  a_venture_director --> a_cost_strategist
  a_marketing_director --> a_gtm_analyst
  a_marketing_director --> a_gtm_checker
  a_venture_director --> a_gtm_checker
  a_marketing_director --> a_gtm_drafter
  a_marketing_director --> a_local_presence_architect
  a_marketing_director --> a_market_analyst
  a_venture_director --> a_market_analyst
  a_marketing_director --> a_marketing_domain_expert
  a_marketing_director --> a_measurement_architect
  a_marketing_director --> a_paid_acquisition_strategist
  a_venture_director --> a_partner_recruiter
  a_marketing_director --> a_pricing_economist
  a_venture_director --> a_pricing_economist
  a_marketing_director --> a_research_scout
  a_venture_director --> a_research_scout
  a_marketing_director --> a_revenue_ops_architect
  a_marketing_director --> a_seo_architect
  a_marketing_director --> a_social_media_strategist
  a_marketing_director --> a_video_producer
```

## [docs/gate-chain-product.md](gate-chain-product.md)

### [The gate-chain product](gate-chain-product.md#the-gate-chain-product)

```mermaid
flowchart LR
    contract["OPERATING_CONTRACT.md<br/>CLAUDE.md, the thin version"] -->|"rules agents read"| agents
    agents["Agents<br/>agents/*.md"] -->|"tool call: git, Task, Workflow"| chain
    chain["Gate chain<br/>pretooluse_bash.py<br/>pretooluse_task.py<br/>workflow_model_gate.py"] -->|"allow"| work["command, sub-agent<br/>or workflow runs"]
    chain -->|"deny + reason code"| agents
    chain <-->|"read and write"| ledgers["Ledgers under ~/.claude<br/>.review_state/ .file_claims/<br/>.agent_budget/ .enforcement/"]
    oversight["Scheduled oversight agents"] -->|"read"| ledgers
```

## [docs/getting-started.md](getting-started.md)

### [Getting started with this runtime bundle](getting-started.md#getting-started-with-this-runtime-bundle)

```mermaid
flowchart TD
    C["clone this repository<br/>to ~/.claude, or beside it"] --> H["copy hooks/, agents/ and<br/>knowledge/model_policy.json"]
    H --> S["merge the hooks block of<br/>settings.json into your own"]
    S --> E["turn enforcement on:<br/>an empty ~/.claude/.enforce"]
    E --> T["run the four gate-chain suites<br/>with pytest"]
    T --> O["optional: scripts/init_repo.sh<br/>wires the oversight roster and GTM to your repo"]
```

## [docs/lane-control-plane/README.md](lane-control-plane/README.md)

### [A ticket's life from start to cleanup](lane-control-plane/README.md#a-tickets-life-from-start-to-cleanup)

```mermaid
flowchart TD
    T["A ticket with acceptance criteria and a size class"] --> PL["Design-class tickets get a reviewed plan first"]
    PL --> LS["The lane starts: a worktree off the base and a named session"]
    LS --> IM["The implementer writes, commits and reviews its own work in a loop"]
    IM --> RV["Every commit is reviewed by Codex or a stand-in"]
    RV -->|"findings"| IM
    RV -->|"clean"| PP["Pre-PR checks: drift review and soundness review"]
    PP --> UA["Local UAT recipe run in the lane browser"]
    UA --> PR["Push and open the pull request into the base"]
    PR --> MG["The pull request merges"]
    MG --> DU["Deployment watch and the post-merge UAT"]
    DU --> PV["Proof video of the filmed run"]
    PV --> CL["Lane save, then cleanup from the main checkout"]
    CO["The coordinator starts lanes and answers their questions"] -.-> LS
    CO -.-> CL
    EN["Hooks refuse the steps that skip the rules"] -.-> IM
```

## [docs/lane-control-plane/console-and-accounts.md](lane-control-plane/console-and-accounts.md)

### [Lane Console, lane-state and accounts](lane-control-plane/console-and-accounts.md#lane-console-lane-state-and-accounts-1)

```mermaid
flowchart TD
    A["Lane records: registry, git, PR, ticket status, transcripts"] --> B["lane-state builds one snapshot"]
    B --> C["Board as text or JSON"]
    B --> D["History file of what happened"]
    E["Console add-on in a session, or the console window"] --> F["Shared watch pass, at most once a minute"]
    F --> G["Outbox of events per lane"]
    G --> H["Deliver: only this lane's undelivered events"]
    H --> I["Lane session receives a prompt"]
    I --> J["Ack moves the cursor forward"]
    K["Usage readings from every session"] --> L["Token Bank: spend and run-out outlook"]
    L --> M["Limit pause at 99 percent"]
    L --> N["Account rotation: leases and picks"]
    M --> H
```

## [docs/lane-control-plane/coordinator.md](lane-control-plane/coordinator.md)

### [The coordinator](lane-control-plane/coordinator.md#the-coordinator-1)

```mermaid
flowchart TD
    A["Operator types the registration command"] --> B["Registration record written for this session"]
    B --> C["Guard hook limits what the session can change"]
    C --> D["Poll runs twice an hour"]
    D --> E["Reads lane state, queue and rc-auto plan"]
    E --> F["Starts queued lanes in fresh tabs up to the cap"]
    E --> G["Answers lane messages and records rulings on tickets"]
    E --> H["Runs cleanups for merged and saved lanes"]
    E --> I["Cuts a release when a lane waits on one"]
    G --> J["Hard gates batched into the question box"]
    I --> J
    J --> K["Operator answers and the coordinator relays it verbatim"]
    F --> L["Handoff file updated, one line per event"]
    G --> L
    H --> L
```

## [docs/lane-control-plane/decisions-and-escalation.md](lane-control-plane/decisions-and-escalation.md)

### [Decisions and escalation](lane-control-plane/decisions-and-escalation.md#decisions-and-escalation-1)

```mermaid
flowchart TD
    A["A choice comes up inside a ticket"] --> B["Check the repository's foundational truths"]
    B --> C["Check the decision log and, if close, its evidence"]
    C --> D["Apply the four deciding principles in order"]
    D -->|"settled"| E["Decide, name the principle, record the use"]
    D -->|"not settled"| F["Consult Codex with the case against the answer"]
    F -->|"check settles it"| E
    F -->|"still open"| G["Message to the coordinator with options and a recommendation"]
    G --> H{"Is it a hard gate"}
    H -->|"no"| I["Coordinator rules and records it on the ticket"]
    H -->|"yes"| J["Coordinator asks the operator in its question box"]
    J --> K["Verbatim relay checked by the lane before it acts"]
```

## [docs/lane-control-plane/enforcement-hooks.md](lane-control-plane/enforcement-hooks.md)

### [Enforcement hooks](lane-control-plane/enforcement-hooks.md#enforcement-hooks-1)

```mermaid
flowchart TD
    A["Session starts or resumes"] --> B["Start hooks add lane facts, quota and queue warnings, and open the console"]
    B --> C["Engineer submits a prompt"]
    C --> D["Prompt hooks register the coordinator, title the session, report a merged pull request"]
    D --> E["Model picks a tool call"]
    E --> F["Before-tool hooks inspect the call"]
    F --> G{"Any hook refuses"}
    G -->|"yes"| H["Refusal reason goes back to the model"]
    H --> E
    G -->|"no"| I["Tool runs"]
    I --> J["After-tool hooks add warnings, back up work, scrub secrets"]
    J --> E
    E --> K["Model ends its turn"]
    K --> L["Stop hooks may push back once"]
    L --> C
    C -.-> M["Context nearly full: the compaction hook saves the engineer's words"]
    M -.-> N["Next start replays the saved words"]
```

## [docs/lane-control-plane/implementer-loop.md](lane-control-plane/implementer-loop.md)

### [The implementer loop](lane-control-plane/implementer-loop.md#the-implementer-loop-1)

```mermaid
flowchart TD
    A["Lane session writes a brief with the AC ledger and kind line"] --> B{"Dispatch gate"}
    B -->|"refused"| A
    B -->|"allowed"| C["Marker comment posted and dispatch recorded"]
    C --> D["Implementer builds and verifies"]
    D --> E["Commit with defect, mechanism and limits stated"]
    E --> F["Review of that commit"]
    F --> G{"Blocking finding"}
    G -->|"yes"| H["One fix commit"]
    H --> F
    G -->|"no"| I["Post the AC ledger and report"]
    I --> J["Lane runs drift review before next dispatch"]
    J --> K{"All criteria met and review clean"}
    K -->|"no"| A
    K -->|"yes"| L["Push and open the pull request"]
```

## [docs/lane-control-plane/landing-and-releases.md](lane-control-plane/landing-and-releases.md)

### [Push, PR and merge](lane-control-plane/landing-and-releases.md#push-pr-and-merge)

```mermaid
flowchart TD
    A["Criteria met, or a time or round limit reached"] --> B["Reviewed head pushed through the pre-push gate"]
    B --> C["Pull request opened into the working branch"]
    C --> D["Every check reports, then one batched fix round"]
    D --> E["Green handoff posted and review requested"]
    E --> F["Lane enrolls the PR in the shared deploy watch"]
    F --> G["Lane merges from its own session"]
    G --> H["Watch reports the merge, then the deployment"]
    H --> I["Post merge steps and ticket status moves"]
    I --> J["Author gives the UAT verdict"]
    J -->|"pass"| K["Ticket accepted and issue closed"]
    J -->|"fail"| L["Follow up PR in the same lane"]
    L --> E
    E -->|"changes requested"| D
    H -->|"deploy failed or late"| M["Reported to the engineer, never re-run by the lane"]
```

### [Releases and the production gate](lane-control-plane/landing-and-releases.md#releases-and-the-production-gate)

```mermaid
flowchart TD
    A["Lane PRs merge into the working branch"] --> B["Finished work waits and a lane needs deployed code"]
    B --> C["Coordinator queues a release ticket"]
    C --> D["Release lane cuts the working branch tip"]
    D --> E["Release PR into the release branch, every lane PR listed"]
    E --> F["Checks report and the merge commit is reviewed"]
    F --> G["Release lane merges, which deploys staging"]
    G --> H["Staging health read back"]
    H --> I["Coordinator asks the operator about production"]
    I -->|"yes"| J["Promote workflow run and watched"]
    I -->|"no"| K["Release stays on staging"]
    F -->|"red tests already on the base"| L["Merge over red, failures filed"]
    L --> G
    F -->|"failed deploy step"| M["Stop and report, no override"]
```

## [docs/lane-control-plane/pre-pr-checks.md](lane-control-plane/pre-pr-checks.md)

### [Pre-PR checks](lane-control-plane/pre-pr-checks.md#pre-pr-checks-1)

```mermaid
flowchart TD
    A["Review loop clean, work believed complete"] --> B["Lane writes a brief with the live criteria pasted in"]
    B --> C["Guardian runs on Codex, read-only"]
    B --> D{"Does the branch touch a soundness axis?"}
    D -->|"yes"| E["Soundness reviewer runs on Codex at the same time"]
    D -->|"no"| F["Lane notes that no axis was touched"]
    C -->|"no report"| G["Same agent runs on Claude with the same brief"]
    E -->|"no report"| G
    C -->|"report"| H["Lane posts the drift review on the ticket"]
    G --> H
    H --> I{"Verdict"}
    I -->|"aligned"| J["Dispatch that opens the PR is allowed"]
    I -->|"drift found or blocked"| K["Fix, or escalate, then run again"]
```

## [docs/lane-control-plane/proof-videos.md](lane-control-plane/proof-videos.md)

### [Proof videos](lane-control-plane/proof-videos.md#proof-videos-1)

```mermaid
flowchart TD
    A["Local UAT runs under the recorder"] --> B["Attempt folder with footage and step log"]
    B --> C{"Judged on the screen: passed?"}
    C -->|"no"| D["Attempt marked unused"]
    C -->|"yes"| E["PR merges"]
    E --> F{"Footage matches merged code?"}
    F -->|"no"| G["Video stays owed: refilm"]
    F -->|"yes"| H["Proof-video agent writes spec and edit"]
    H --> I["Build: voice, captions, cards, compose"]
    I --> J["Check sheet against the report"]
    J --> K["Lane attaches video to the ticket"]
    K --> L["Private upload, read back"]
    L --> M["Owed gate clears"]
```

## [docs/lane-control-plane/reviews-and-codex.md](lane-control-plane/reviews-and-codex.md)

### [Reviews, Codex and the stand-ins](lane-control-plane/reviews-and-codex.md#reviews-codex-and-the-stand-ins-1)

```mermaid
flowchart TD
    A["Implementer makes a commit"] --> B["Availability probe"]
    B -->|"answers"| C["Codex reviews the commit"]
    B -->|"fails"| D["Wait about 30 seconds, probe again"]
    D -->|"answers"| C
    D -->|"fails again"| E["Codex proven down"]
    E --> F["Review agent reviews the same target"]
    E --> G["Commit added to the owed list"]
    C --> H{"Blocking finding?"}
    F --> H
    H -->|"yes"| I["One fix commit, reviewed on its own"]
    I --> B
    H -->|"no"| J["Pre-review marker stamped with the commit"]
    J --> K["Push and PR creation allowed"]
    G --> L["Catch-up Codex review once the probe passes"]
```

## [docs/lane-control-plane/session-hygiene.md](lane-control-plane/session-hygiene.md)

### [Session hygiene](lane-control-plane/session-hygiene.md#session-hygiene)

```mermaid
flowchart TD
    A["Session starts or resumes"] --> B["Start hook recomputes lane facts"]
    B --> C["Compaction nears"]
    C --> D["Pre-compaction hook saves the engineer's words"]
    D --> E["Start hook hands them back verbatim"]
    F["Background subagent dispatched"] --> G["Watch monitor armed"]
    G --> H{"Quiet for 12 minutes?"}
    H -->|"yes"| I["Stale line: investigate, stop, rerun"]
    H -->|"no"| J["Agent finishes"]
    J --> K["Leftover wait loop checked"]
    K --> L{"All close conditions hold?"}
    L -->|"yes"| M["Print the safe-to-close marker"]
    L -->|"no"| N["Name what still holds"]
```

### [Lane save and cleanup](lane-control-plane/session-hygiene.md#lane-save-and-cleanup)

```mermaid
flowchart TD
    A["Lane ending or planned stop"] --> B["Save posts a lane state comment"]
    B --> C["Mark saved for the console"]
    C --> D["Account check at the save point"]
    D --> E["Safe-to-close marker if conditions hold"]
    E --> F["Engineer closes the tab"]
    F --> G["Cleanup from a main checkout session"]
    G --> H["Dry run plans removals and refusals"]
    H --> I["Delete merged remote branches"]
    I --> J["Hand over UAT and proof video"]
    J --> K["Remove worktree and local branches"]
    K --> L["Stop lane browser and read back"]
```

## [docs/lane-control-plane/starting-a-lane.md](lane-control-plane/starting-a-lane.md)

### [Starting a lane](lane-control-plane/starting-a-lane.md#starting-a-lane-1)

```mermaid
flowchart TD
    A["Engineer opens a fresh session in the main checkout"] --> B["Start command reads and judges the ticket"]
    B --> C["Pick an existing lane or a new slug"]
    C --> D{"Account check"}
    D -->|"stop or fatal"| X["Session halts and names the problem"]
    D -->|"ok"| E["Setup-only run creates worktree and branch"]
    E --> F["Session enters the worktree and checks where it is"]
    F --> G["Lane rules linked and read, lane facts loaded"]
    G --> H["Session named after the ticket"]
    H --> I["Ticket moved to in progress where allowed"]
    I --> J{"Defect someone else observed"}
    J -->|"yes"| K["Reproducer dispatched in the background"]
    J -->|"no"| L["Report criteria first, then plan or dispatch"]
    K --> L
```

## [docs/lane-control-plane/tickets-and-plans.md](lane-control-plane/tickets-and-plans.md)

### [The ticket as the source of truth](lane-control-plane/tickets-and-plans.md#the-ticket-as-the-source-of-truth)

```mermaid
flowchart TD
    A["Ticket filed with an intake research block"] --> B["Lane session reads the live ticket"]
    B --> C["Criteria review comment posted with a description fingerprint"]
    C --> D{"Has the description changed since the review"}
    D -->|"yes"| C
    D -->|"no"| E["Acceptance criteria and UAT steps stand"]
    E --> F["AC ledger seeded from the criteria"]
    E --> G["Local UAT recipe written and run from scratch"]
    F --> H["Implementer dispatches measured against the ledger"]
    G --> I["Recipe posted on the ticket before human review"]
    H --> I
    I --> J["Post-merge UAT on the dev deployment where one exists"]
```

### [Size class and the plan stage](lane-control-plane/tickets-and-plans.md#size-class-and-the-plan-stage)

```mermaid
flowchart TD
    A["Lane start reads the latest size class line"] --> B{"Which class"}
    B -->|"nit"| C["Fixed inline, never a ticket"]
    B -->|"small"| D["Brief the implementer with the ledger"]
    B -->|"design"| E["Lane session writes a plan comment"]
    E --> F["Plan reviewer and one Codex consult"]
    F --> G{"Blockers found"}
    G -->|"yes, and rounds remain"| E
    G -->|"no"| H["Plan review comment posted"]
    H --> I["Implementer briefed with the plan verbatim"]
    I --> J{"Design change needed mid-loop"}
    J -->|"yes"| K["Implementer reports plan revision needed"]
    K --> E
```

## [docs/lane-control-plane/uat-and-browser.md](lane-control-plane/uat-and-browser.md)

### [UAT and the lane browser](lane-control-plane/uat-and-browser.md#uat-and-the-lane-browser-1)

```mermaid
flowchart TD
    A["Review loop clean, branch pushed, checks green"] --> B["Recipe posted on the ticket and rehearsed from scratch"]
    B --> C["Lane browser started and signed in from the saved sign-in"]
    C --> D["The uat command probes which engine can run"]
    D -->|"Codex answers"| E["Codex drives the lane browser, filmed"]
    D -->|"Codex down on two probes"| F["Claude runs the same steps, filmed"]
    E --> G["Handoff comment posted on the ticket"]
    F --> G
    G --> H["PR merges and the dev deployment serves it"]
    H --> I["Dev UAT in a visible browser, engineer signs in"]
    I --> J{"Author's verdict"}
    J -->|"pass"| K["Ticket moves to accepted"]
    J -->|"fail"| L["Follow-up PR in the same lane, then repeat"]
```

## [docs/runtime-parts.md](runtime-parts.md)

### [The books: the rules every session reads](runtime-parts.md#the-books-the-rules-every-session-reads)

```mermaid
flowchart TD
    F["the repo's FOUNDATIONS truths<br/>outrank everything"] --> C["~/.claude/CLAUDE.md<br/>how every session decides"]
    C --> LR["~/.claude/lane-rules.md<br/>loaded only in a lane"]
    C --> PR["live/procedures/<br/>opened at the step they govern"]
    C --> D["decisions.md, the decision log<br/>the engineer's past answers"]
    D -->|"settles a choice, never lifts a gate"| S["a session's decision"]
    LR --> S
    PR --> S
```

### [The agent bench: one Markdown file per agent](runtime-parts.md#the-agent-bench-one-markdown-file-per-agent)

```mermaid
flowchart LR
    S["a session"] --> DW["Development workflow<br/>implement, test-writer, explore, git-ops"]
    S --> RV["Review<br/>code-reviewer, plan-reviewer, trust-architect"]
    S --> OV["Oversight roster<br/>sentinel, board-steward, launch-director"]
    S --> GTM["Go-to-market department<br/>marketing-director and its bench"]
    S --> V["Venture department<br/>venture-director and its bench"]
```

### [The review machinery: every commit reviewed before it lands](runtime-parts.md#the-review-machinery-every-commit-reviewed-before-it-lands)

```mermaid
flowchart TD
    I["the implementer agent<br/>writes and commits"] --> CA{"codex-available<br/>answers?"}
    CA -- yes --> CX["codex exec review<br/>of that commit"]
    CA -- "no, twice" --> RA["review-agent, the same review<br/>commit listed as owed"]
    CX --> V{"blocking findings?"}
    RA --> V
    V -- yes --> FX["one fix commit"] --> CA
    V -- "dismiss one" --> REF["consult-referee"]
    V -- "none" --> PUSH["pre-push gate,<br/>then the pull request"]
```

### [The lane system: one ticket, one lane](runtime-parts.md#the-lane-system-one-ticket-one-lane)

```mermaid
flowchart LR
    T["a ticket"] --> N["new-lane<br/>worktree and session"]
    N --> W["the implementer's<br/>review loop"]
    W --> PR["pull request<br/>into the working branch"]
    PR --> M["merged, then the UAT"]
    M --> CL["/lane-save, then /lane-cleanup"]
    CO["the coordinator session"] -->|"starts and answers"| N
```

### [Remote control and the phone console: every session reachable](runtime-parts.md#remote-control-and-the-phone-console-every-session-reachable)

```mermaid
flowchart LR
    H["rc-record.py<br/>a session hook"] --> RW["rc-watch<br/>every minute"]
    RW -->|"turns Remote Control back on,<br/>renames"| S["each Claude Code session"]
    S --> PH["the phone app"]
    LC["lane-console-remote-start.sh"] --> CON["the Lane Console,<br/>on a private network"]
    CON --> PH
```

## [docs/start-here.md](start-here.md)

### [The whole system](start-here.md#the-whole-system)

```mermaid
flowchart LR
    BENCH["the agent bench<br/>live/agents/"] --> COORD["the coordinator session<br/>starts lanes from the queue"]
    COORD --> LANE["one lane per ticket<br/>its own worktree and session"]
    LANE --> REV["review of every commit<br/>Codex, or review-agent"]
    REV --> PR["pull request<br/>into the working branch"]
    PR --> REL["a release<br/>from the working branch into main"]
    REL -.->|"the next ticket"| COORD
```

### [How the agents talk](start-here.md#how-the-agents-talk)

```mermaid
sequenceDiagram
    participant OP as the operator
    participant CO as the coordinator
    participant LS as a lane session
    participant IM as the implementer agent
    participant RV as Codex or review-agent
    OP->>CO: the queue of tickets, in order
    CO->>LS: start the lane for the next ticket
    LS->>IM: dispatch with the ticket and the plan
    IM->>RV: review this commit
    RV-->>IM: findings, each marked blocking or not
    IM->>IM: one fix commit, reviewed again
    IM-->>LS: report: what is done and how it was checked
    LS->>CO: a question it cannot settle itself
    CO-->>LS: the answer, or one question to the operator
    LS-->>OP: the pull request, green, for a person's review
```

## [docs/subsystems/account-rotation.md](subsystems/account-rotation.md)

### [At a glance](subsystems/account-rotation.md#at-a-glance)

```mermaid
flowchart TD
  L["launchd job, every 120 seconds<br/>(on the author's machine)"] --> C["the rotate tool's check command"]
  C --> U["read live usage, update state,<br/>detect external switches, evaluate the STAY rule"]
  U --> P["preconditions enforced: circuit breaker,<br/>browser_held, schedules DISABLED, state.lock"]
  P --> T{"hard trigger fires?"}
  T -- no --> OK["no switch"]
  T -- yes --> F{"accounts.json<br/>unattended_switch_enabled<br/>is the literal true?"}
  F -- "absent, false or any other value" --> A["alert hard_trigger_switch_needed,<br/>exit 0, no browser"]
  F -- "literal true" --> W["a real switch, after the check's<br/>own lock is released"]
  W --> R["check's exit is the switch's:<br/>10 switched, 6 to 9 failed"]
```

## [docs/subsystems/codex-review.md](subsystems/codex-review.md)

### [At a glance](subsystems/codex-review.md#at-a-glance)

```mermaid
flowchart TD
  C["codex_review.sh<br/>repo root and pathspec"] --> A{"codex_available.sh passes?<br/>binary, auth file, root-owned consent marker"}
  A -- "no: exit 20 or 21" --> X["refused, nothing sent"]
  A -- yes --> N{"passing canary under 30 days old<br/>in .review_state/codex/"}
  N -- "no: exit 22" --> X
  N -- yes --> E["egress denylist and rename check,<br/>diff and size cap, scratch export"]
  E -- "exit 12, 13, 16 or 17" --> X
  E --> S{"detect-secrets egress scan clean?"}
  S -- "no: exit 14" --> X
  S -- yes --> I["codex runs under env -i,<br/>auth copied in, removed on exit"]
  I --> J["last message validated against review_schema.json"]
  J --> W["advisory findings written<br/>under .review_state/codex/"]
```

## [docs/subsystems/concurrency-and-claims.md](subsystems/concurrency-and-claims.md)

### [At a glance](subsystems/concurrency-and-claims.md#at-a-glance)

```mermaid
sequenceDiagram
  participant S as an agent's Bash call
  participant G as gate 4 in pretooluse_bash.py
  participant F as file_claims.py
  participant L as .file_claims/ ledger
  participant P as posttooluse_bash.py
  S->>G: git commit naming its paths
  G->>F: claim the paths plus the worktree commit-mutex token
  F->>L: under the admission lock, read live claims, check overlap
  alt another live agent overlaps
    F-->>G: contested, claim nothing
    G-->>S: under enforcement, poll up to 45 s, then deny naming the holder
  else clear
    F->>L: write one claim file for the whole set
    G-->>S: the commit runs
    S->>P: PostToolUse or PostToolUseFailure
    P->>P: record commit authorship
    P->>L: release the claim by tool_use_id
  end
```

## [docs/subsystems/gate-chain.md](subsystems/gate-chain.md)

### [Architecture: fast path, dispatcher, shared library](subsystems/gate-chain.md#architecture-fast-path-dispatcher-shared-library)

```mermaid
flowchart TD
  B["a Bash command"] --> S{"hooks/bash_gate.sh<br/>matches a pattern?"}
  S -- no --> RUN["the command runs,<br/>no Python started"]
  S -- yes --> D["hooks/pretooluse_bash.py<br/>reads the event once"]
  D --> O["issue_create_observer.py<br/>observes, never blocks"]
  D --> G["the gates in fixed order,<br/>first block wins"]
  G -- "a gate blocks" --> E{"enforcing() in _lib.py?"}
  E -- yes --> DENY["deny"]
  E -- no --> LOG["logged to .enforcement/log.jsonl"]
  G -- "no gate blocks" --> ASK["ask gates 7 and 8"]
  LOG --> ASK
  ASK -- "nothing to ask" --> RUN
```

## [docs/subsystems/gtm-department.md](subsystems/gtm-department.md)

### [Mission lifecycle, in one paragraph](subsystems/gtm-department.md#mission-lifecycle-in-one-paragraph)

```mermaid
flowchart LR
  O["the operator launches a mission<br/>through the gtm skill"] --> D["marketing-director<br/>a direct top-level Agent call"]
  D --> I["INTAKE<br/>goal recorded verbatim"]
  I --> C["CLARIFY<br/>bench questions, operator cards"]
  C --> P["PLAN<br/>approved by the operator"]
  P --> PR["PRODUCE<br/>one artifact per workstream"]
  PR --> CV["CONVERGE<br/>dissent ledger, exit_contract.py"]
  CV --> PS["PRESENT<br/>artifacts plus the verbatim verdict"]
```

## [docs/subsystems/knowledge-and-primers.md](subsystems/knowledge-and-primers.md)

### [At a glance](subsystems/knowledge-and-primers.md#at-a-glance)

```mermaid
flowchart LR
    M["a repo's own manifest<br/>(edited by hand)"] --> R["scripts/repo_manifest.py register"]
    R -->|"the only writer"| G["knowledge/repo_registry.json<br/>(generated)"]
    G --> J["scripts/disk_janitor.sh<br/>sweeps each registered repo's worktrees"]
    G --> O["schedules/run_oversight_job.sh<br/>finds and runs the browser-pool priming script"]
    G --> A["hooks/agentarch_metric_check.py<br/>expands repo slugs, bounds-checks roots"]
    L["the standing recommendation ledger"] -->|"metric commands"| A
```

## [docs/subsystems/live-testing.md](subsystems/live-testing.md)

### [At a glance](subsystems/live-testing.md#at-a-glance)

```mermaid
flowchart TD
    A["an agent: browser-ops or product-qa"] -->|"claim"| P["live-testing/browser_pool.py"]
    P -->|"a free numbered slot,<br/>or exit 3 when all six are leased"| A
    A --> T["a call to its slot's browser tool"]
    T --> H{"PreToolUse: hooks/block_prod_mutations.py<br/>reads the per-machine policy file"}
    H -- "outside the policy" --> D["denied under enforcement,<br/>recorded otherwise"]
    H -- "inside the policy" --> B["the slot's browser"]
    B --> R["PostToolUse: hooks/redact_browser_phi.py<br/>a scrubbed copy of the output, under enforcement"]
    A -->|"release when done"| P
```

## [docs/subsystems/mirror-sync.md](subsystems/mirror-sync.md)

### [At a glance](subsystems/mirror-sync.md#at-a-glance)

```mermaid
flowchart LR
    P["the private repo<br/>at the installed commit"] --> S["runtime-mirror sync<br/>live/bin/runtime-mirror"]
    Q["the private repo<br/>at the revision given"] --> T["scripts/public_tree.py<br/>build, check, apply, scan"]
    X["docs/runtime-mirror/private-by-rule.json"] -->|"paths kept out"| T
    X -->|"paths kept out"| S
    K["the scrub rules: the machine-local config,<br/>then the repo's own, private by rule"] -->|"scrub"| S
    K -->|"scrub"| T
    G["docs/lane-control-plane/package-files.json<br/>and the package's files on this machine"] -->|"package-text guard"| S
    G -->|"package-text guard"| T
    S -->|"live, lane-additions<br/>and its docs pages"| C["the public clone,<br/>committed locally, never pushed by either"]
    T -->|"every other tracked path,<br/>scrubbed and scanned"| C
```

## [docs/subsystems/operator-surface.md](subsystems/operator-surface.md)

### [What it is for](subsystems/operator-surface.md#what-it-is-for)

```mermaid
flowchart TD
    K["a skill: lane-start, lane-cleanup<br/>or the GTM clarify step"] --> O["python3 scripts/operator_surface.py<br/>--repo, the main checkout"]
    O --> H{"the repo's manifest tracked<br/>and identical to HEAD?"}
    H -- no --> E1["exit 1 manifest-uncommitted"]
    H -- yes --> G["scripts/repo_manifest.py get operator_input"]
    G --> N{"kind is github_issues?"}
    N -- no --> E4["exit 4: the skill's own branch<br/>for that kind decides"]
    N -- yes --> C["the subcommand: gh calls, plus the committed<br/>issue helper as python3 -I for create, append, resolve"]
    C --> J["one JSON object on stdout<br/>(search-rulings: lines)"]
```

## [docs/subsystems/oversight-install.md](subsystems/oversight-install.md)

### [At a glance](subsystems/oversight-install.md#at-a-glance)

```mermaid
flowchart TD
    L["launchd fires a job"] --> W["schedules/run_oversight_job.sh"]
    W --> D{"the DISABLED marker present?"}
    D -- yes --> SK["skipped-disabled heartbeat,<br/>claude not launched"]
    D -- no --> S["a headless claude session"]
    S -->|"START, then END over the same file"| HB["the job's heartbeat file"]
    SK --> HB
    DS["a daily job's first step"] --> A["hooks/heartbeat_audit.py<br/>heartbeats against the job list and launchctl list"]
    WD["the watchdog, no LLM:<br/>schedules/run_watchdog.sh"] --> A
    A -.->|"reads"| HB
    WD --> N["a local desktop notification"]
```

## [docs/subsystems/oversight-wheel.md](subsystems/oversight-wheel.md)

### [What it is](subsystems/oversight-wheel.md#what-it-is)

```mermaid
flowchart LR
    LD["launchd, on a cadence"] --> W["schedules/run_oversight_job.sh<br/>with a prompt from schedules/prompts"]
    W --> S["a headless claude session:<br/>a scheduled agent or the issue wheel"]
    X["a session, by name"] --> D["one of the seven<br/>dispatch-only seats"]
    S -->|"findings"| T["the issue tracker,<br/>board-steward's rules"]
    D -->|"findings"| T
    S --> H["the job's heartbeat"]
    WD["the watchdog:<br/>schedules/run_watchdog.sh"] -->|"runs hooks/heartbeat_audit.py"| H
```

## [docs/subsystems/proof-video.md](subsystems/proof-video.md)

### [At a glance](subsystems/proof-video.md#at-a-glance)

```mermaid
flowchart TD
    UAT["a filmed local UAT, built into a proof video"] --> ATT["proof-video attach<br/>posts the video to the ticket"]
    ATT -->|"youtube.py upload attempt-dir"| YT["live/lib/proof-video/youtube.py"]
    DEMO["a demo or on-demand mp4,<br/>run by a person or on the operator's yes"] -->|"youtube.py upload-file"| YT
    YT --> SEC["the stored token,<br/>read by secret name through gcloud"]
    YT --> API["YouTube Data API:<br/>only the methods in ALLOWED"]
    API --> PR["private video in the<br/>PR proof videos playlist"]
    API --> DP["private video in a private playlist<br/>a person made, Demo by default"]
    YT --> REC["the youtube record: the attempt's state.json,<br/>or one file per video for upload-file"]
```

## [docs/subsystems/review-ladder-lane-land.md](subsystems/review-ladder-lane-land.md)

### [At a glance](subsystems/review-ladder-lane-land.md#at-a-glance)

```mermaid
flowchart TD
    L["scripts/lane.sh land"] --> C{"every commit over base_ref..lane tip<br/>has its precommit key in the ledger?"}
    B["a lane.sh sync base merge"] -.->|"keyed on its resolution delta,<br/>git show --remerge-diff"| C
    C -- "no: unreviewed-commit or unreviewed-merge" --> X["the land's review check, --explain:<br/>each commit and the diff to review"]
    X --> R["hooks/record_review.py --commit sha<br/>from the lane worktree"]
    R -->|"land again"| L
    C -- yes --> M["the land's own merge commit,<br/>made by plumbing, owes no review"]
```

## [docs/subsystems/review-ladder-reviewer-identity.md](subsystems/review-ladder-reviewer-identity.md)

### [At a glance](subsystems/review-ladder-reviewer-identity.md#at-a-glance)

```mermaid
sequenceDiagram
    participant D as Dispatcher
    participant R as Reviewer agent
    participant Rec as record_review.py
    participant G as precommit_review_gate.py
    D->>Rec: --print-key --paths (read-only)
    Rec-->>D: the frozen key
    D->>R: brief carrying the key
    R-->>D: final line REVIEW-VERDICT key clean
    D->>Rec: --clean with the three reviewer ids
    Rec->>Rec: verify type, brief key, verdict line, corroboration
    Rec-->>D: row stamped bind=1, or a reason code
    D->>G: git commit
    G->>G: from ENFORCE_FROM, a clean row needs bind=1 and a required type
```

## [docs/subsystems/review-ladder-round-counting.md](subsystems/review-ladder-round-counting.md)

### [At a glance](subsystems/review-ladder-round-counting.md#at-a-glance)

```mermaid
flowchart TD
    A["record_review.py call with --paths"] --> B["paths brought to one repo-relative spelling (D4)"]
    B --> C["keep rows on the same boundary:<br/>half of the union shared (D2)"]
    C --> E["drop rows a later commit landed (D5)"]
    E --> F["group by overlapping paths,<br/>the largest group is the chain (D6)"]
    F --> G["round = chain size + 1"]
    G --> H["decide() and the ledger write"]
    H --> I["log line with outcome= (D1)<br/>LOG-ONLY: nothing refuses"]
```

## [docs/subsystems/review-ladder.md](subsystems/review-ladder.md)

### [At a glance](subsystems/review-ladder.md#at-a-glance)

```mermaid
flowchart TD
    R["a reviewer agent reviews the pending content"] --> REC["record_review.py --pre-commit<br/>--clean or --blockers n"]
    REC --> L[".review_state/last_reviewed<br/>row keyed precommit:digest"]
    C["git commit -- paths"] --> G["gate 3b: precommit_review_gate.py"]
    G --> D["digest of git diff HEAD -- paths"]
    D --> Q{"a clean row for this digest?"}
    L -.-> Q
    Q -- yes --> OK["the commit proceeds"]
    Q -- "no row, or blockers" --> DENY["the commit is denied"]
```

## [docs/subsystems/scratchpad-mirror.md](subsystems/scratchpad-mirror.md)

### [At a glance](subsystems/scratchpad-mirror.md#at-a-glance)

```mermaid
flowchart LR
    S["Stop, SubagentStop or PreCompact"] --> M["scratchpad_mirror.py mirror"]
    M --> F["find the scratchpad by session id"]
    F --> RS["rsync -a, never --delete,<br/>at most 200 MB by size tiers"]
    RS --> MR["the mirror folder .scratch_mirror"]
    B["SessionStart"] --> RE["scratchpad_mirror.py restore"]
    MR --> RE
    RE --> P["a missing or empty scratchpad<br/>is copied back"]
    J["scripts/disk_janitor.sh stage f"] -- "reaps old mirrors of sessions not live" --> MR
```

## [docs/subsystems/skills-and-commands.md](subsystems/skills-and-commands.md)

### [Skill vs. command, in this runtime](subsystems/skills-and-commands.md#skill-vs-command-in-this-runtime)

```mermaid
flowchart TD
    U["the user types the slash name"] --> K{"a skill or a custom command?"}
    M["the model matches a skill's description"] --> S["Skill tool"]
    K -- skill --> S
    S --> SK["~/.claude/skills/*/SKILL.md<br/>with any helper scripts"]
    SK --> T["instructions load into the calling turn,<br/>or a subagent returns a finished result"]
    K -- "custom command" --> C["~/.claude/commands/*.md<br/>one file: frontmatter and body"]
    C --> B["the body runs as the procedure"]
```

## [docs/subsystems/telemetry-and-spend.md](subsystems/telemetry-and-spend.md)

### [At a glance](subsystems/telemetry-and-spend.md#at-a-glance)

```mermaid
flowchart LR
    AB["agent_budget.py<br/>joins its claims and stops ledgers"] --> SP[".agent_budget/spend.jsonl"]
    SP --> CR["churn_report.py<br/>seven health metrics"]
    SP --> DR["daily_spend_rollup.py<br/>once a day"]
    DR --> RO[".agent_budget/daily_rollup.jsonl"]
    DR --> SA["spend_attribution.py enrich"]
    SA --> EN[".agent_budget/spend_enriched.jsonl"]
    SP --> CB["cycle_budget.py<br/>built, not yet wired"]
    CT["cycle_telemetry.py"] --> CY["cycle records under telemetry/"]
```

## [docs/subsystems/workflows-and-orchestration.md](subsystems/workflows-and-orchestration.md)

### [The Workflow tool's role](subsystems/workflows-and-orchestration.md#the-workflow-tools-role)

```mermaid
flowchart LR
    U["Understand<br/>parallel read-only readers"] --> P["Plan<br/>one proposal"]
    P --> PR["independent Opus plan review"]
    PR --> E["Execute<br/>implementers split by file"]
    E --> V["Verify<br/>Opus lenses"]
    V -- "a lens refutes, rounds left" --> E
    V -- "confirmed, or the round cap reached" --> R["Report<br/>done or NOT_done"]
```

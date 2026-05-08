# Startup Pressure Test

## Verdict

Useful OSS/devtool wedge. Weak as a standalone startup unless it focuses tightly on Apple app teams using coding agents, CI, or parallel simulator workflows.

## Scorecard

| Area | Score | Read |
|---|---:|---|
| Pain intensity | 3/5 | Simulator contamination is painful when it happens, but many teams treat it as local cleanup noise. |
| Buyer clarity | 2/5 | The early user is clear; the buyer is not unless this becomes CI/release infrastructure. |
| Urgency | 3/5 | Urgent during release screenshot/upload work; less urgent during normal development. |
| Differentiation | 3/5 | Identity-proofed simulator lanes are sharper than generic simulator automation. |
| Speed to validate | 5/5 | Can validate with real Apple app repos immediately. |
| Founder advantage | 4/5 | Strong local pain from multi-app, multi-agent shipping work. |

## Core Assumption

Developers using agents or parallel simulator workflows lose enough time to stale app installs and simulator identity collisions that they will add a lane preflight before trusting screenshots, streams, or App Store evidence.

## Fatal Flaws

| Risk | Severity | Why It Matters | Fast Test |
|---|---|---|---|
| Current behavior may be good enough | High | Many teams already reset simulators manually or run isolated CI devices. | Post examples of stale screenshot failures and ask Apple devs if this has happened in the last 30 days. |
| Market may be too narrow | High | Solo devs may like it but not pay or contribute. | Find 10 teams shipping multiple Apple apps with agents/CI and ask for their current cleanup script. |
| Too much overlap with test runners | Medium | Appium, XCTest, and Maestro already own broad simulator automation. | Position SimLanes only as identity/lane proof before existing tools run. |

## Competition

- Current behavior: `simctl uninstall`, `simctl erase`, Xcode DerivedData cleanup, manual Simulator.app restarts.
- Direct adjacency: `serve-sim` for streaming, Appium/XCUITest for automation, Maestro for black-box mobile flows.
- Differentiation: SimLanes is not a test runner. It proves the installed app identity and simulator lane ownership before evidence is trusted.

## First 10 Users

1. Apple devs using Claude Code/Codex to ship multiple local app repos.
2. Indie teams with iOS/watchOS/visionOS targets and App Store screenshot workflows.
3. OSS maintainers around `serve-sim`, Appium, Maestro, and simulator tooling who understand the failure mode.

## 2-Week MVP

- Build: local CLI, manifest schema, identity proof, queue locks, screenshots, markdown/json reports, `serve-sim` handoff.
- Cut: dashboard, hosted service, CI SaaS, automatic simulator creation, account syncing.
- Test: run on 5 real multi-platform Apple apps and publish one failure/fix report plus one upstream `serve-sim` PR.

## Build In Public Angle

Lead with the failure mode: "This screenshot was not my app." Then show the tool proving source identity, installed identity, lane lock, and screenshot evidence. The public story is stronger as an engineering reliability tool than as a generic simulator manager.

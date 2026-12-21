# GaKuna | How the results answer Objectives 3 and 4

[Research objectives and KPI definitions, Manuscript v3](./CpE16%20-%20GaKuna%20-%20RD%20IMRaD%20Manuscript%20v3.pdf) · [Results and Discussion by Objective v2, pages 3–10](./CpE16%20-%20GaKuna%20-%20Results%20and%20Discussion%20by%20Objective%20v2.pdf#page=3)

**Objective 3 evaluates PPO itself.** It asks how the learned policy selects routes and coordinates signs, and how its decisions perform against seven indicators.

**Objective 4 compares methods.** It asks what PPO gains or loses relative to fixed signage, shortest-path routing and deterministic hazard-aware routing under the same conditions.

The same observation can answer both questions. For example, PPO V2 reached the exit in 172 of 188 reachable starts (Objective 3). This represents 22 more completions than fixed signage and 12 fewer than shortest-path routing (Objective 4). The comparison reuses the same trials.

## Objective 3 | How well did PPO perform?

> To implement PPO in Unity ML-Agents and evaluate its evacuation signage decisions in simulated fire and earthquake scenarios against seven performance indicators.

### What the implementation demonstrated

Unity ML-Agents trained two distinct policies. **V2** selected the next point or STOP for one traveler. **V3B** proposed a configuration for five signs simultaneously. A successful V2 route does not establish that five independently displayed directions form a coherent plan. The experiments used separate evaluation sets.

[Table 10, page 3](./CpE16%20-%20GaKuna%20-%20Results%20and%20Discussion%20by%20Objective%20v2.pdf#page=3) isolates the effect of preventing revisits. Adding the restriction to V1 eliminated 19 loops while completions remained at 163. V2 completed 172 routes. The restriction accounts for the absence of loops. The study did not isolate which additional change produced the nine extra completions.

### Evidence for each of the seven indicators

| KPI and question | Result and location | What the evidence establishes |
|---|---|---|
| 1. Route completion — Did PPO reach an accessible exit? | Tables 10 and 14, pp. 3 and 7. Each V2 seed completed 172/188 reachable starts (91.5%) or 172/200 total starts (86.0%). | Completion is quantified. The 12 unreachable starts explain the denominator difference. Nine correct stops and 12 premature stops were recorded across all 200 starts. |
| 2. Thermal exposure — Did the selected routes reduce exposure? | Table 11 and accompanying text, p. 4. Only 75/172 V2 completions had full heat coverage. The four methods each averaged 1.101 score-seconds on 72 matched starts with complete coverage. | The comparison provides no evidence of lower exposure for PPO. Of the 72 matched starts, 70 originated on the ground floor. Evidence for stair travel is limited. |
| 3. Blocked pathway avoidance — Did PPO avoid obstructions? | Table 14, p. 7. V2 avoided blocked attempts in 128/135 starts (94.8%) across 27 conditions containing closures. | Avoidance is quantified. Stops count as avoidance, so the rate must be interpreted alongside completion and premature stops. |
| 4. Evacuation time — How long did the selected paths take? | Tables 15–16, pp. 8–9. The V2 mean was 12.77 s on 138 matched starts and 14.51 s in the Node 11 sensitivity analysis. | The estimates describe a single simulated traveler. Timing was applied after route selection. Physical evacuation time and direct PPO optimization of travel time remain unverified. |
| 5. Route efficiency — How close was PPO to the shortest accessible distance? | Table 15, p. 8. Mean V2 efficiency was 97.3% on 138 matched completions. | The selected paths were close to the shortest accessible distances in this subset. Failed starts were excluded. |
| 6. Dynamic hazard adaptability — Did PPO change its decision when necessary? | Heat update experiment following Table 11, p. 4. None of 93 eligible V2 paths per seed changed after the temperature update. | The observed change frequency was 0/93. The study did not independently identify which updates required rerouting, so an adaptability success rate cannot be calculated. |
| 7. Signage consistency — Did all five signs form a coherent plan? | Table 12, p. 5. V3B seed 41209 repeated one plan across 40 cases. Four proposals passed the coverage check and 36 were replaced. Raw outcomes included 51 supported exits, 120 stops, 18 unverified directions and 11 blocked directions. | The 10% acceptance rate measures the coverage check. A consistency rate requires verifying all five paths and whether every STOP was appropriate. The checked system’s 119 exits matched the reference alone. |

**Supporting result.** Table 13 (p. 6) measures computation time. V2 generated a complete trajectory in a median of 3.522 ms, with a 95th percentile of 6.379 ms. This measures laptop execution. It excludes wireless transmission, physical sign activation and occupant travel.

**Answer to Objective 3.** PPO was implemented and evaluated for both route selection and joint signage. The experiment quantified route completion, obstruction avoidance and route efficiency. Exposure and travel time remain conditional on coverage and modeling assumptions. The available evidence does not establish that PPO consistently selected the safest and fastest guidance, responded appropriately to changing heat or coordinated all five signs without reference substitution. The pooled scenarios do not support separate effectiveness claims for fire and earthquake conditions.

## Objective 4 | How did PPO compare with the alternatives?

> To compare PPO with fixed signs, shortest-path routing and deterministic hazard-aware routing on matched simulated conditions and report the trade-offs between completion, hazard avoidance and travel efficiency.

[Tables 14–16, pages 7–9](./CpE16%20-%20GaKuna%20-%20Results%20and%20Discussion%20by%20Objective%20v2.pdf#page=7) provide the direct comparisons. Each column uses the same eligible starts for every method.

| Method | Completion (188 reachable) | Avoidance (135 with closures) | Mean efficiency (138 matched) | Mean modeled time | Node 11 sensitivity |
|---|---:|---:|---:|---:|---:|
| Fixed signage | 150 (79.8%) | 85 (63.0%) | 100.0% | 12.27 s | 14.01 s |
| Shortest path | 184 (97.9%) | 125 (92.6%) | 93.4% | 13.73 s | 15.47 s |
| Hazard-aware | 182 (96.8%) | 123 (91.1%) | 96.4% | 13.07 s | 14.81 s |
| **PPO V2** | **172 (91.5%)** | **128 (94.8%)** | **97.3%** | **12.77 s** | **14.51 s** |

### What each comparison answers

- **Against fixed signage.** PPO completed 22 more routes and recorded 43 fewer blocked attempts. Fixed signage had a shorter mean time by 0.50 s on shared successes. The matched comparison excluded its 50 blocked attempts.
- **Against shortest-path routing.** PPO completed 12 fewer routes and recorded three fewer blocked attempts. On shared successes, PPO had higher mean route efficiency and a shorter mean time by 0.96 s.
- **Against hazard-aware routing.** PPO completed ten fewer routes and recorded five fewer blocked attempts. On shared successes, PPO had higher mean route efficiency and a shorter mean time by 0.30 s.

**What Table 16 adds.** The preliminary Node 11 observation was approximately 14 s, compared with 7.12 s in the model. Substituting 14 s for the 35 direct Node 11 starts increased every method’s mean by approximately 1.74 s. The other 103 starts retained their original durations. The ranking remained unchanged because the adjustment was identical across methods. The 35 starts represent simulation cases sharing one reference value, not 35 independent field measurements.

**Answer to Objective 4.** PPO V2 achieved the highest blocked pathway avoidance rate. Shortest-path routing achieved the highest completion rate. Fixed signage had the shortest modeled time among common successes but the lowest overall completion rate among reachable starts. The results establish a descriptive trade-off between completing routes and avoiding blocked attempts. They do not establish overall superiority or a reduction in actual evacuation time.

## Interpretation and source records

The route comparison comprised 40 conditions with five related starts per condition. Each V2 seed used the same evaluation set. The rates are descriptive, and the three seeds do not constitute three independent sets of conditions.

- [Route outcomes](./UnitySimulation/Artifacts/v2-outcomes.csv) and [KPI audit](./GaKuna%20-%20Results%20Kit/10-v2-kpi-audit.csv) support Tables 10, 14 and 15.
- [Time and exposure records](./UnitySimulation/Artifacts/v2-travel.csv), [travel assumptions](./UnitySimulation/Artifacts/v2-travel-profile.json) and [heat update results](./UnitySimulation/Artifacts/v2-results.md) support Tables 11 and 15 and the original estimates in Table 16.
- [Joint sign decisions](./UnitySimulation/Artifacts/v3b-signs.csv) and [laptop benchmark](./UnitySimulation/Artifacts/v2-windows-latency.json) support Tables 12 and 13.

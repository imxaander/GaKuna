# Objective 1. Test Scenario Validation Results and Discussion

**Objective 1.** To integrate temperature observations and pathway states into a two-floor route model that distinguishes missing or stale data from confirmed observations.

**Validator:** Pat Richard P. Magcawas, Head of Disaster Risk Reduction and Management (DRRM), Colegio de Muntinlupa

**Overall assessment:** Valid as written, with recommendations for accuracy and practicability.

## Scope of the validation

The DRRM Head reviewed the 16 proposed simulation cases for the first two floors of Building 2 at Colegio de Muntinlupa. The review covered the correspondence of the modeled layout with the evacuation plan, the realism of the hazard conditions and the interpretation of route warnings. The validation used the deterministic routing graph in the dashboard with hardware control disabled. The assessment concerned the suitability of the scenarios. PPO performance, physical sign operation and speaker output were outside its scope.

## Findings from the professional review

Table 8 summarizes the validator’s comments and relates them to the conditions represented in the [Test Scenario Validation Report, version 4](../CpE16%20-%20GaKuna%20-%20Test%20Scenario%20Validation%20v4.docx). The case references identify examples relevant to each comment. They do not represent individual ratings.

**Table 8. DRRM assessment of the proposed test scenarios**

| Area of review | Validator’s assessment | Relevance to Objective 1 |
|---|---|---|
| A. Layout correspondence | The validator confirmed that the modeled layout matched the Building 2 evacuation plan. | The review supported the use of the five sign locations, three stairways and single modeled exit as the spatial basis for the scenarios. |
| B. Obstruction and pathway accessibility | The validator recommended assessing whether a passage remained safe and passable after an obstruction was detected. He also raised the case in which both directions contained obstructions and emphasized the need to assess detection accuracy. | Cases 03, 04 and 13 distinguished a reported blockage from an unknown passage. Case 07 represented two closed stairways with a third route available. These cases did not establish whether a partially obstructed passage remained usable. |
| C. Fire behavior and route warnings | The validator identified combustible materials, oxygen availability, the rate of fire spread, radiation, convection and conduction as factors relevant to route selection. He questioned whether a dashed route should remain visible after a fire report or the expiration of a blockage report. | Cases 11, 14 and 16 illustrated how the graph handled elevated temperatures and uncertain access. The scenarios used assigned conditions and did not predict the spread of fire along a route. |
| D. Expired reports and sign visibility | The validator recommended considering material-specific burning temperatures and possible fire spread when reassessing a passage after a report expired. He also recommended evaluating LED visibility in heavy smoke. | Case 16 demonstrated the effect of report age on the route display. The dashboard simulation did not measure the visibility of physical signs in smoke. |

## Discussion

### Obstruction detection and passage accessibility

The review identified a distinction between detecting an obstruction and determining whether a traveler could pass the affected location. In Case 03, a reported closure excluded the left stairs. In Case 04, the left stairs lacked a current access report. Both cases directed the traveler from Node 21 toward the right stairs, although the evidence supporting the decision differed. The displayed direction alone therefore did not establish whether the original passage was closed or unverified.

The distinction became more important when several passages were affected. In Case 07, the middle and right stairs were closed and the graph retained the left stairs. In Case 06, closure of the only exit approach resulted in STOP at all five starting nodes. These cases established the graph response to specified closures. The validator’s question about obstructions in both directions remained unresolved for partial obstructions because the scenarios supplied no independent assessment of the remaining usable space or the safety of passage.

### Thermal conditions and the interpretation of dashed routes

In Case 05, the surface temperature reading at Node 22 was unavailable. The dashboard marked the routes from all three upper-floor nodes as tentative. In Case 09, the surface temperature reading at Node 23 was unavailable, although the air temperature at that node was 34 °C. The dashboard marked the routes from Nodes 22 and 23 as tentative and displayed no warning for Node 21. These cases illustrated how the model retained uncertainty about surface temperature even when an air temperature reading was available.

In Case 11, the graph selected the warmer left route because the right stairs were closed and access to the middle stairs was unverified. The selection reflected the graph’s priority for confirmed accessibility. The review identified the limits of that decision when the thermal conditions could change before a traveler reached the affected area. The simulation did not model fuel properties, oxygen availability or heat transfer through the building. The review therefore provided no basis for classifying the warmer route as safe throughout the traversal.

In Case 14, the simulated fire report changed access to the left stairs to unknown, while the dashboard continued to display a dashed path across them. In Case 16, the blockage report was six seconds old and exceeded the five-second validity limit. The graph returned the passage to unknown and displayed the dashed path again. **The report had expired, but the passage had not been confirmed clear.**

Both cases exposed a potential ambiguity in the display. A dashed line represented a tentative path in the graph, yet its presence could be interpreted as permission to proceed. The validator raised the question of whether the line should disappear. The recorded comments did not specify a final display rule or establish that the passage had reopened.

## Conclusion for Objective 1

The professional review supported the correspondence of the modeled layout with Building 2 and the suitability of the 16 scenarios as written. The dashboard cases demonstrated that confirmed closures, missing observations and expired reports produced distinct information states in the route model. The principal limitation concerned the interpretation of those states. An obstruction report did not quantify the remaining accessibility of a passage, and an expired report did not establish that a hazard had cleared.

The assessment provided qualitative evidence for the scenario design. The supplied responses contained no individual case ratings, independently verified obstruction measurements, fire-spread observations or heavy-smoke visibility trials. Consequently, the review did not establish a numerical validation rate, blockage-detection accuracy or physical evacuation safety.

# Visual risk rubric (pilot)

Use only the visible relationship between the camera rider's likely path and nearby traffic or obstacles. Judge the situation at the window end, using changes over the preceding frames. These are subjective visual labels. They do not measure speed, distance, probability of a crash or time to collision.

| CSV label | Use when | Example |
|---|---|---|
| low | Visibility is adequate and no specific conflict is apparent at the end of the window. | Traffic is moving steadily in separate paths or a vehicle ahead is maintaining an apparently stable gap. |
| caution | A plausible conflict is developing, or there is a visible constraint requiring attention, with no clear immediate conflict yet. | A car edges toward the rider's path, a person moves toward the curb, or parked vehicles obscure a crossing. |
| high | A clear conflict with the rider's likely path is already happening or looks imminent within the observed scene. | A road user cuts directly into the path at visibly close range and the gap closes rapidly. |
| unrateable | The available footage is insufficient to distinguish the other levels. | Camera looks away, view is obstructed, a cut breaks motion continuity, or it is too dark to judge. |

Describe the cue in plain language, for example: "White car drifts toward the rider's lane while the gap appears stable." Don't assign high simply because a vehicle is large in one frame; look for position, direction, and change. Don't map uncertainty to low. Keep unrateable as an explicit annotation; exclude it from the first three-class classifier, record the exclusion count, and keep the original rows.

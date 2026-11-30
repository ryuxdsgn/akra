# Mode `shots`: HyperFrames scene storyboard

**AI video is weak at explaining concepts** (abstract AI clips leave viewers confused). All visuals are built as code and rendered with HyperFrames (see references/build.md): animated diagrams, real objects and simple drawn characters. No generative AI video or images.

## Splitting into scenes
- **9:16** format, 1080×1920.
- One scene per narration sentence or phrase; each scene lasts **2–6 seconds** (a fast rhythm protects retention). Inside a scene longer than 3 seconds, plan a change of focus (zoom, pan, pop-in) so no frame stays still for more than 3 seconds.
- Timecodes `t_start`/`t_end` in seconds, covering the whole narration **without gaps**. The first scene starts at 0. After the voiceover is done, timecodes are adjusted to the real word timing.
- Scene types:
  - `diagram` (**default**): a HyperFrames scene. The `prompt` field holds the scene description: the object, what moves, which arrows/labels appear, and their order.
  - `stock`: licensed, credited footage (e.g. gameplay), only if the channel's style bible allows it. The source credit goes in the description.

- **Staging budget:** at most **one prop interaction** per episode (a handover, a pickup, bending over to take or put something down) unless the story cannot work without more. These beats caused most revision rounds (hands through props, wrong grips, bodies that float off furniture); every extra one needs its own pose lab and close-up check. Prefer a prop that is already in hand at the start, and tell the rest with gesture and face.
- **Continuity:** follow `story_logic` from the script. A prop or character state set in one scene (holding, sitting, put down) carries into the next scene unless the action that changes it is shown.

## Writing a `diagram` scene description
Write in English (scene descriptions are internal; on-screen text still uses the channel language), one short paragraph:

`[object from the style bible], [what moves + direction], [arrows/labels that appear and when], [camera focus: zoom to which part]`

If the style bible asks for an environment, also name the **place** at the start of the description (e.g. `Night city street, lamp-lit sidewalk: ...`).

If the style bible uses **cinematic depth** (4 layers + depth of field), the description must state these three things in one opening sentence:
- **Layers:** the content of the far / mid / near layers (near may be "none").
- **Focus:** the sharpest object (always the main object).
- **Light:** the visible light source + the key light direction and rim light color.

If the style bible asks for **real objects**, also add:
- **Material:** the main object's material + 2–3 small details that make it recognizable (e.g. `brushed steel shell, perforated door mesh, rubber feet`).
- **Overlay:** if the scene explains something invisible (heat, current, pressure), write it as a layer on top of the object (`thermal overlay on the pan`), do not replace the object with an abstract shape.

If the style bible makes the **main object 3D** (Three.js), also add:
- **3D camera:** the move in one phrase (`slow orbit left + dolly in`, `top-down push`), and which parts move, open or come apart (`lid lifts, gasket glows`). Labels and overlays stay flat on top; name the part each label points at.

If the scene contains **people** (historical figures, inventors, "you" the viewer), draw them as a **cartoon character** (SVG drawn in the scene, or a library item if the channel has a rig), not a silhouette:
- **Cast:** character name + a fixed look (hair, clothes, accessories) that stays the same in all of the episode's scenes, e.g. `Host: parted dark hair, round glasses, white lab coat, navy tie`. Children use child proportions (big head).
- **Acting:** one pose per beat (e.g. `neutral`, `point`, `think`, `surprise`, `happy`), triggered by a **word** in the narration (`point on "first"`). Emotion comes from the approved story, not guessed from the transcript.
- **Gaze:** where the eyes look (the object being explained).
- The mouth does **not** move with the narrator; lip-sync is only for quotes spoken by that character themselves.
- A character does not replace the real object: they point at/hold/react to the object, and the object remains the visual hero.

Format: `Layers: far <...>, mid <...>, near <...>. Focus: <hero>. Material: <material + details>. Light: <source>, warm key from <direction>, cyan rim from <direction>. Then: <action as usual>`
With a character, add after `Focus`: `Cast: <character> <position>, <pose> on "<word>", gaze <target>.`
With two or more characters, or a character touching furniture, add the depth planes: `Depth: back <furniture + who lies/sits on it>, mid <who stands, nearest last>, front <props between camera and cast>.` Characters standing side by side keep at least a shoulder width apart, nobody stands on a prop, and a body on a bed or sofa stays inside it. The builder turns this into `cast.plane(...)` + `r34kit.layered(...)` (references/rig34.md, if present).

Example:
> Ballpoint pen tip rolls across paper; at 1s the barrel turns translucent to reveal the ink tube; cyan arrows show ink flowing down onto the ball; label "ball socket" fades in; slow zoom to the tip.

Example with cinematic depth:
> Layers: far rainy night street with lit shop windows and bokeh, mid car dashboard with glowing screen, near blurred A-pillars. Focus: windshield wiper. Light: street lamps through the windshield, warm key from upper left, cyan rim from the screen on the right. Then: the wiper arm sweeps once and the rain sensor glows; cyan label "rain sensor" pops in above.

Example with a character:
> Layers: far workshop wall with a tool rack, mid blueprint of a windmill, near none. Focus: blueprint. Cast: Host (lab coat, round glasses) left of the board, think on "wonder", point at the blades on "first", gaze the blueprint. Light: ceiling lamp, warm key from upper right. Then: pill "TURNS WIND INTO WORK" pops under the windmill.

Rules:
- Real objects first, diagrams later: plain boxes, blobs or icons are only allowed for things that are truly invisible (molecules, waves). Everyday objects are always drawn as the object itself.
- One visual idea per scene. If you need two ideas, split into two scenes.
- Labels are allowed and encouraged, but at most 3 words and they must not cover the caption below.
- Follow the palette and shapes in the active channel's `style-bible.md` so all episodes look like one series.
- Accuracy matters more than beauty: the direction of force, flow and order of motion must match the source in the script.
- The opening scene (0–2 seconds) must show the object or its paradox right away. Do not open with a title.

## Blocking plan (house-map envs)
An episode whose shots or build use a house-map env (id `house_*` or a prefix listed in `library/house_map.json`, drawn from a house map) carries a **`blocking`** list in the Episode Package: where each character stands in each beat, in map cm, checked by machine **before the build** (`scripts/staging.py`). The validator refuses such an episode without a passing plan. Other envs may use it too; an env without the staging helpers is skipped with a WARN.

One entry per shot or beat:

| field | meaning |
|---|---|
| `t_start` / `t_end` | the beat in seconds (or `"shots": [first, last]`: shot indices, the span of those shots) |
| `env`, `variant` | the env and its variant `<camera>_<mood>[_<framing>]`, e.g. `front_wide_malam_medium` (camera, mood, framing wide/medium/close) |
| `cast` | `{NAME: {x, y}}` in map cm (NAME = the env's cast name in capitals), or `"layout"` (the whole cast on `env.stage(variant)`), or `NAME: "layout"` for one. Optional per character: `facing` (compass degrees: 0 north, 90 east), `moving: true` (walks during the beat: pose QA does not compare that character there; the spot is where they stop), `offscreen: true` (enters or exits through a frame edge) |
| `reach` | optional, one or a list: `{"who", "limb", "dir", "cm", "height_cm"}`, the travel envelope of a limb. `dir` = `back` (default), `front`, `left`, `right` of `facing`, or compass degrees; `cm` = how far the limb travels on the floor plan, `height_cm` = how high it rises |
| `interacts` | pairs that talk to or act on each other, e.g. `[["HOST", "GUEST"]]` |
| `props` | optional named props the reach must clear: `{name: {x, y[, r]}}` (r cm, default 10) or `{name: {rect: [x, y, w, h]}}`; also drawn on the sheet |
| `acting` | optional: who acts in the beat (default: the whole cast) |
| `layout_deviation_reason` | text (≥ 40 characters), or `{NAME: text}`: why someone stands more than 60 cm from the env's layout spot |

`python3 skills/akra/scripts/staging.py check <episode.json>` prints a table per beat and character (map spot, screen feet, on-screen height in px, height ratio against the shot's main row, size against the tallest, distance from the layout spot, nearest neighbour in cm and px, interact distances, reach gaps) and FAILs when:
- **Height ratio:** on-screen height off its real height ratio to the shot's main row by more than ±8 %. Animals count at normal size.
- **Too far:** an `interacts` pair stands more than 150 cm apart, or closer than 40 cm.
- **Lost in the back:** an acting character is under 70 % of the tallest one's on-screen height (animals: under 70 % of the largest scale). A `layout_deviation_reason` turns this one into a WARN.
- **Layout deviation:** more than 60 cm from the env's layout spot without a reason of at least 40 characters.
- **Off frame:** the body box leaves the frame; in a medium framing, feet below the caption band top (`brand.cap_top`) count as off frame.
- **Overlap:** a nearer body covers more than 15 % of another's body box, or any of a face.
- **Reach:** another character or a named prop lies within a reach envelope plus 15 cm (floor plan), or the envelope touches their body box on screen.

`python3 skills/akra/scripts/staging.py sheet <episode.json>` writes `<render_path>/blocking_sheet.png`: one row per entry, the floor plan with cast dots, facing, camera and view cone, reach envelopes and props on the left, the camera frame (the variant's background, shot once with one headless Chrome and cached) with each body box at its real screen size and the caption band on the right. Look at it before building. After the build, pose QA (`staging` check) compares the built feet and scale with the plan.

Example (one beat of a leg-raise episode):

```json
"blocking": [
  {"t_start": 11.07, "t_end": 18.64, "env": "house_dining", "variant": "front_wide_malam_medium",
   "cast": {"HOST": {"x": 527, "y": 230, "facing": 90}, "GUEST": {"x": 577.3, "y": 186.2},
            "CAT": {"x": 458.1, "y": 266.6}},
   "reach": {"who": "HOST", "limb": "leg_back", "dir": "back", "cm": 45, "height_cm": 30},
   "interacts": [["HOST", "GUEST"]],
   "props": {"chair": {"rect": [560, 209, 42, 42]}, "remote": {"x": 458.1, "y": 266.6, "r": 9}},
   "layout_deviation_reason": {"CAT": "The cat sleeps on the remote at the host's foot depth, clear of the leg."}}
]
```

## Policy gate
YT-AUTH-2 (setting and props differ from the last 3 episodes), YT-COPY-2 and YT-SYN-1 in youtube-policy.md.

## Output
Fill-in sheet with setup, shot table, continuity check and scene patterns: `templates/shot-plan.md`.

Table `# | t_start–t_end | narration | type | scene description`. Save to `shots[]` in the Episode Package. Continue to the `build` mode.

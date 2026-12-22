# Plan: a Render Hub panel inside 3ds Max

Written 22 December 2026.

**State on 22 December 2026:** the panel, the Vantage part, **Check this PC**, the licence limits and the new dashboard
are built and pass their tests with stand-ins. Later that day both got a new look and became interactive. Nothing has
run on a real Windows PC yet. The report from step 1 is still the next thing needed. Two things changed: everything also
works on a single PC, and one picture is shared between PCs only after you choose a leading PC under **Settings**.

## The goal

You stay in 3ds Max. The panel lists every camera in the open scene. You tick the cameras, pick the output folder and
click **Render**. The ten PCs do the rest, and you keep working.

## What happens when you click Render

1. **Check.** The panel checks that the output folder can be reached, and looks for missing textures and for textures on
   your own `C:` or `D:` drive, which the other PCs can't see.
2. **Copy.** It saves a copy of the scene to the Render Hub folder on the NAS. Your open scene and its name don't change,
   and later edits don't affect the render. Textures from your own drive are copied along.
3. **Send.** It tells the Render Hub controller which cameras, which output folder and which renderer.
4. **Share.** Render Hub hands the work to the PCs, as it does today.
5. **Report.** The panel shows progress for each camera and an **Open folder** button when it's done.

## How the work is shared

| You pick | V-Ray (final quality) | Vantage (fast) |
|---|---|---|
| One camera, still | All PCs work on the one picture | One PC, the fastest free one the scene fits on |
| Several cameras, still | One camera per PC | One camera per PC |
| Animation | Each PC renders different frames | Each PC renders different frames |
| Scene too big for a 5070 | Big cards render it; the 5070 PCs help with their processors if the scene uses the CUDA engine | Only the bigger cards |

## The panel

**Always visible**
- Cameras, found automatically and refreshed when you open a scene or add, rename or delete a camera. Clicking a name shows
  that camera in the viewport.
- Still or animation. The frame range comes from the scene.
- V-Ray or Vantage.
- Output folder, remembered for each scene.
- **Render**, then the progress of your renders.

**Under More options, filled in for you**
- Picture size (from the scene), file format, priority, and what to do with a scene that is too big for the small cards.

**It protects you from**
- Overwriting: a second render of the same camera is saved as `_v02`, `_v03` and so on.
- Rendering with missing textures: you see the list first, and can still choose to render anyway.

The dashboard, now with a new design, is there for watching all PCs, changing priorities and reading logs.

## How Vantage fits in

Two separate things, and both are useful:

- **Looking around.** V-Ray already has a Live Link button that opens your scene in Vantage on your own PC. Keep using it;
  there is no need to rebuild it.
- **Rendering on the farm.** The panel exports the scene in the format Vantage reads (`.vrscene`), and Render Hub starts
  Vantage on each PC through its command line.

What Chaos says, and what that means here:

| Fact | What it means |
|---|---|
| Vantage has a command line for the camera, size, frames and output file [1] | Render Hub can start it without anyone clicking |
| Chaos staff called it "a bit limited" in September 2026. A user there says the denoiser type and render elements can't be set [2]. Another user couldn't get it to render in June 2026 [3] | It has to be tested on one of your PCs before I build on it |
| Several PCs can't share one picture, and memory isn't combined [3] | One picture is always rendered by one PC |
| The supported list names GeForce RTX 50 cards, but not the RTX PRO 5000 Blackwell [4] | The 5070s and 5090s are listed. The PRO 5000 has to be tried |
| Some V-Ray materials and light settings aren't supported [5] | Pictures can differ from V-Ray. Use one renderer for a whole project |
| I found no render node licence for Vantage | Count on one Vantage licence for each PC that renders at the same time, and ask Chaos to confirm |

Render Hub gets a setting for how many Vantage licences you own, so it never starts more than that.

## Building it, in order

### Step 1. Check one real PC first

A small **Check this PC** tool. You double-click it on one PC with 3ds Max, and it writes one report file to send me. It
answers what I can't find out from here:

- Versions of 3ds Max, V-Ray, Vantage and the graphics driver.
- Does V-Ray GPU accept the switch to the processor that I built last time?
- Does Vantage render a small test scene from the command line, with the right camera?
- How long do saving a copy and exporting for Vantage take?
- Does 3ds Max find textures that lie next to the scene copy?
- Where does V-Ray keep its list of helper PCs, so that you don't have to fill it in by hand?

*Done when:* the report from one 5070 PC and from the PRO 5000 PC is back.

### Step 2. The panel, with V-Ray

- The panel in 3ds Max, with everything listed above except Vantage.
- A Render Hub menu and a toolbar button. Aimed at 3ds Max 2024 and newer; step 1 shows which versions you have.
- The controller accepts renders from the panel with its own key. That key can only add, watch and stop renders. It can't
  change PCs or settings.
- The PC installer adds the panel, without administrator rights.

*Done when:* you tick three cameras in a real scene, click **Render**, and three correct pictures arrive in the folder.

### Step 3. Vantage

- Export for Vantage, the Vantage choice in the panel, a new bridge in Render Hub, and the licence limit.
- If exporting locks 3ds Max for longer than about two minutes, one farm PC does the export instead.
- If the command line fails in step 1, this step waits for an answer from Chaos, and step 2 is still fully usable.

*Done when:* the same three cameras come out of Vantage, and a 100-frame animation has no missing frames.

### Step 4. All ten PCs

- One evening render with all ten PCs, one very large scene, and one picture shared by all.
- Fix what the logs show, then update the guide.

### Later, if you want it

- Several PCs per camera when you have fewer cameras than PCs.
- PCs that render without 3ds Max, through V-Ray Standalone, if the pictures come out identical.
- The same kind of panel in Unreal.

## What I test here, and what only you can test

- **Here:** the panel's look and logic with a stand-in for 3ds Max, sharing, licence limits, texture checks and version
  numbers, next to the 30 tests that already exist.
- **At your office:** anything that needs real 3ds Max, V-Ray, Vantage or Windows. That's why step 1 comes first.

## What I need from you

1. The report from step 1, from one 5070 PC and the PRO 5000 PC.
2. The NAS folder Render Hub may use for scene copies, for example `\\NAS\RenderHub`. Copies are deleted after 14 days.
3. How many V-Ray render node licences and Vantage licences you own.

## Sources

1. [Vantage command line options](https://documentation.chaos.com/space/LAV/124520960.md)
2. [Chaos forum, September 2026: Vantage command line options](https://forums.chaos.com/t/vantage-command-line-options/190969)
3. [Chaos forum: Vantage and render farm](https://forums.chaos.com/t/vantage-and-render-farm/122796)
4. [Vantage system requirements](https://documentation.chaos.com/space/LAV/124753566.md)
5. [V-Ray for 3ds Max features in Vantage](https://documentation.chaos.com/space/LAV/124621427.md)

Also used: [Live Link](https://documentation.chaos.com/space/LAV/125143081.md),
[V-Ray scene export](https://documentation.chaos.com/space/VMAX/113575461.md),
[3ds Max plug-in packages](https://help.autodesk.com/cloudhelp/2025/ENU/MAXDEV-Developer/files/writing_plug-ins/plugin_package/packaging_plugins.html),
[3ds Max saving a copy](https://help.autodesk.com/cloudhelp/2026/ENU/MAXScript-Help/files/MAXScript-Tools-and-Interaction/File-Access/3ds-Max-Scene-Files-Access/GUID-624D3D05-B15D-4A97-9F15-DA35CDB0DDD2.html)

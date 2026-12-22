# Render Hub

One dashboard for all office PCs, and a panel inside 3ds Max. You tick cameras, choose an output folder and click
**Render**. Every PC that can take the work does a share of it. It also works with a single PC.

**Not yet proven:** all of this was tested with stand-ins on a Mac. The first real PC still has to show that it works with
your 3ds Max, V-Ray and Vantage. That is what **Check this PC** is for.

## What it can and can't combine

- **Speed adds up.** Ten PCs render ten frames, views or strips at the same time. Faster PCs get more of them.
- **Graphics memory doesn't.** A scene has to fit in one card: 12 GB on a 5070, 32 GB on a 5090, 48 GB on the PRO 5000.
  When a scene is too big for a card, Render Hub keeps that render on the bigger ones, or lets the smaller PCs help with
  their processors. See "Scenes too big for the small cards".
- **Corona renders on the processor only.** Your graphics cards don't make it faster. V-Ray GPU and Unreal use the cards.

| | How it is shared |
|---|---|
| 3ds Max animation | Each PC renders different frames |
| 3ds Max views | Each PC renders a different camera |
| One large 3ds Max still, together | V-Ray's or Corona's own distributed rendering, with Render Hub starting the helpers |
| One large 3ds Max still, in strips | 3ds Max renders strips and joins them |
| Unreal animation | Each PC renders a different frame range through Movie Render Queue |

An Unreal still can't be split. Render several as frames of one Level Sequence, and each PC takes different ones.

## Start with one PC

1. Copy this folder to the PC and double-click **Install on this PC**. It needs no administrator rights. It downloads
   Python (11 MB) from python.org.
2. The dashboard opens in the browser. Choose a password.
3. Open the Start menu and start **Check this PC**. It makes a tiny test scene and renders it with everything it finds.
   The report lands on your desktop. Your own scenes are not touched.
4. Start 3ds Max again, open a scene and choose **Render Hub, Render cameras** in the menu.

With one PC, nothing else has to be set. Only this PC can reach the dashboard, and scene copies stay on it.

## Rendering from 3ds Max

1. Tick the cameras. Click a name to look through that camera.
2. Choose **Still** or **Animation**, then the scene's own renderer or **Vantage**.
3. Choose the output folder and click **Render**.

- The panel saves a copy of the scene and renders that, so you can go on working. Your file and its name don't change.
- A second render of the same camera is saved as `_v02`, `_v03` and so on. Nothing is overwritten.
- Missing textures are listed before anything starts. **Render anyway** starts it all the same.
- Textures on your own drive are copied along when other PCs take part.
- **Vantage** can be chosen once a PC has passed the Vantage part of **Check this PC**.

## In the dashboard

- **Now** shows the current render. Click the picture for full screen. There, the wheel or a click zooms in, and dragging
  moves around. Zoomed in, a PNG or JPG is shown in its full size.
- Drag along the lines at the bottom to go through the finished frames. The arrow keys do the same.
- **PCs** shows a slab for each PC. It lights up while the PC works. Click it for details.
- The water moves when you touch it and then comes to rest, so an open dashboard takes next to nothing from a render. If
  Windows is set to show no animations, everything stays still.

## Adding the other PCs

**Before you start**

1. Put scenes, textures and output on a shared folder that every PC opens under the same address, for example
   `\\SERVER\Projects`. Use that address in scenes too, not `D:\` or a mapped drive.
2. Install the same versions of 3ds Max, V-Ray or Corona and their plugins, or of Unreal, on every PC.
3. Turn off sleep in Windows, and keep the PCs signed in. A locked screen is fine.
4. Make sure Windows treats the office network as Private.

**On the first PC**

1. Start **Let other PCs join** from the Start menu and allow the firewall question.
2. In the dashboard, open **Settings** and enter a folder on the NAS for scene copies, for example `\\NAS\RenderHub`.
3. Enter how many render licences you own, so that no more PCs than that render at once.

**On each other PC**

1. Open the first PC's address, for example `http://PC-01:8750`, and sign in.
2. Choose **Add a PC**, download the package and unzip it.
3. Double-click **Install on this PC** in the unzipped folder, then run **Check this PC** there too.

The first PC has to stay on, because the dashboard runs on it.

## Unreal projects

- Switch on the plugins **Movie Render Queue** and **Python Editor Script Plugin** in the project.
- Save a Movie Render Queue preset that writes EXR, PNG or JPG. Movie Render Graph presets don't work yet.
- Cache cloth, water and particle simulations. Add warm-up frames in the preset's anti-aliasing settings.
- Each PC keeps its own copy of the project and only copies what changed. The first render on a PC is slow, because
  Unreal prepares its shaders.

## One large still, together

On the PC that leads, open V-Ray's or Corona's distributed rendering window once and add the other PCs to its list.
Render Hub then reserves those PCs, starts their helper program and lets them go afterwards. Choose the same PC under
**Settings, One picture on several PCs**, and the panel in 3ds Max uses it too. Until then, one PC renders one picture.

For V-Ray GPU, Chaos says the helping PCs also need V-Ray Standalone installed. For a scene that only fits the PRO 5000,
let that PC lead.

## Scenes too big for the small cards

V-Ray GPU can run its CUDA engine on the processor as well as on a graphics card. So the PRO 5000, and the 5090s if the
scene fits in 32 GB, render on their cards, and the other PCs render the same scene on their processors, from normal RAM.

1. In 3ds Max, set V-Ray GPU to the **CUDA** engine, not RTX, and save the scene.
2. In the panel, open **More options** and set **Too big for a card** to **Use processor and RAM**.
   In the dashboard's **New render**, choose the **Graphics card needed**: 24 GB or more for the 5090s and the PRO 5000,
   40 GB or more for the PRO 5000 alone. Then set **PCs with a smaller card** to **Use their processor and RAM**, and say
   how much RAM those PCs need.

If you leave the card on **Any card**, Render Hub finds the limit itself when a card reports that its memory is full.

Good to know:

- Every PC still loads its own copy of the scene. The PRO 5000's memory can't be used by another PC.
- A processor is usually much slower than a graphics card, so those PCs add less. Near the end of an animation, Render Hub
  stops giving frames to a PC that would hold up the rest.
- CUDA doesn't use the ray tracing part of RTX cards, so the big cards may be slower than with the RTX engine. Time a few
  frames both ways before a long render.
- **Check this PC** tries the processor. On the first real test, look at a small PC in the dashboard: its processor should be
  busy and its card close to 0%. Compare one of its
  frames with one from the PRO 5000 before you start the full render.

## Licences

- **V-Ray:** Chaos asks for one render node licence per PC that renders.
- **Vantage:** I found no render node licence for it. Count one Vantage licence per PC that renders with it, and ask Chaos
  to confirm.
- **3ds Max:** Autodesk says render nodes managed by its Backburner need no 3ds Max licence of their own. Ask Autodesk
  whether that covers your setup before you rely on it.

Enter how many V-Ray and Vantage licences you own under **Settings**.

## When something goes wrong

- **A PC crashes or is switched off:** after about 90 seconds its frames go to the other PCs. If it was only out of touch
  and nobody took its work, it goes on where it was.
- **The first PC restarts:** the others keep rendering and report back when it returns.
- **The NAS is away or almost full:** renders wait and try again every three minutes, for about two hours. After that,
  choose **Render what is missing** in the dashboard.
- **A PC's clock is wrong:** Render Hub makes up for it.
- **The list of renders is damaged by a power cut:** Render Hub uses its copy from the last hour and keeps the damaged file.
  The PCs don't have to be set up again.

Limits: 100,000 frames in one render, and 500 cameras in one click. The dashboard lists the last 200 finished renders and
keeps logs for 30 days. Your pictures are never deleted.

## If a program is in an unusual place

Create `%LOCALAPPDATA%\RenderHub\settings.json` on that PC and restart it:

```json
{
  "name": "PC-03",
  "max": {"2026": "E:\\Autodesk\\3ds Max 2026\\3dsmaxcmd.exe"},
  "unreal": {"5.6": "E:\\UE_5.6\\Engine\\Binaries\\Win64\\UnrealEditor-Cmd.exe"},
  "vantage": {"installed": "E:\\Chaos\\Vantage\\vantage_console.exe"},
  "helpers": {"vray": "...", "vray_gpu": "...", "corona": "C:\\...\\DrServer.exe"}
}
```

## Security

- The dashboard needs the password. The PCs and the dashboard sign every message with the farm key, which is in the PC package:
  don't share that file.
- The panel in 3ds Max has its own key. It can start renders, and watch and stop the ones it started. It can't change PCs
  or settings.
- Until you start **Let other PCs join**, only the PC itself can reach the dashboard.
- The dashboard uses plain HTTP. Keep it inside the office network and never forward its port to the internet.
- A 3ds Max scene or Unreal project can run its own scripts, so only render files you trust.

## Forgotten password

On the PC with the dashboard, open PowerShell and run this, then open http://localhost:8750 there:

```powershell
& "$env:LOCALAPPDATA\RenderHub\python-3.13.9\python.exe" "$env:LOCALAPPDATA\RenderHub\controller\run_controller.py" --reset-password
```

## Removing it

Start **Remove Render Hub** from the Start menu. On the PC with the dashboard, it asks whether to remove that too. The
Windows firewall rule "Render Hub" stays, because only an administrator can remove it.

## Trying it without the PCs

`python3 demo/run_demo.py --pcs 1` shows the dashboard with one simulated PC at http://localhost:8761, and
`python3 demo/run_demo.py` with ten at http://localhost:8760. Add `--pictures` and a folder to see pictures of your own.
`python3 tests/run_all.py` runs the tests, which use stand-ins for 3ds Max, V-Ray, Vantage, Unreal and Qt. Where PySide6 is
installed, four more tests check the panel's look and its mouse clicks with real Qt. `tests/test_stress.py` holds the
outages, power cuts and odd input from the stress test.

The fonts Instrument Sans and Instrument Serif are free to use under the SIL Open Font License, which is next to them.

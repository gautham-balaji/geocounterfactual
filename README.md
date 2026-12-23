# GeoCounterfactual

Ask what three new dams would do to a real valley in five years, and it draws the
satellite picture. A critic written in plain arithmetic checks each picture against
physical rules and sends it back if one breaks.

![The app after replaying a run: the valley before and after, with the critic's verdict](docs/replay.png)

This is a final-year project at VIT Chennai, and a research prototype. It draws what an
intervention *could* look like. It doesn't predict what will happen.

## How it works

Five steps run as a loop in [LangGraph](https://github.com/langchain-ai/langgraph):

1. **Read the scene.** Sentinel-2 bands and a height map for one of 15 dry watersheds in
   India, or for a scene you upload.
2. **Plan it.** A language model turns "build 3 check-dams" into a plan. Ordinary
   hydrology on the height map decides where the dams go.
3. **Work out the limits.** How much greener and wetter the land can get in the time given.
4. **Draw it.** Stable Diffusion 1.5 with ControlNet, fine-tuned on Indian watersheds,
   paints only the part that changes.
5. **Judge it.** Four rules. A picture that breaks one goes back to step 4 with a mask of
   the pixels that were wrong, for up to three tries.

| | The critic's rule | What it can and can't tell you |
| --- | --- | --- |
| R1 | Water can't rest on a slope above 2.5° | Never failed in our tests, because the plan already keeps water off slopes |
| R2 | Plants can't grow faster than the land allows | Uses infrared estimated from colour |
| R3 | New green has to reflect light the way plants do | Same estimate, so it catches odd greens, not realistic ones |
| R4 | Land outside the work must stay as it was | Can't fail with this generator, which never touches that land. It guards against bugs |

## Does the critic help?

Share of pictures that broke at least one rule, 30 runs each:

| | Critic only watching | Critic sending back |
| --- | ---: | ---: |
| Stable Diffusion 1.5 | 7% (2) | 3% (1) |
| Fine-tuned version | 13% (4) | 3% (1) |

It points the right way, but these are differences of a few pictures, and 30 runs is too
few to prove it. Nobody has yet compared a generated picture with a dam that was really
built. [`academic_supplement/`](academic_supplement/) has the full table, the method and
[a longer list of what doesn't work yet](academic_supplement/limitations.md).

## Try it

**Replay two real runs.** No GPU, keys or server needed:

```bash
npm install
npm run build:replay
npm run preview
```

One run was approved first time. The other was sent back twice and still didn't pass,
which is what the critic is for. The pictures, scores and messages are as recorded in
October 2026. Only the waiting is shortened.

**Run the whole thing.** You need Python 3.12, a Google Earth Engine account, and
[`backend/.env.example`](backend/.env.example) copied to `.env` and filled in:

```bash
python -m venv venv
venv\Scripts\activate            # macOS or Linux: source venv/bin/activate
pip install -r backend/requirements.txt
npm install
npm run dev:all
```

Without a Gemini key the planner falls back to reading keywords. Pictures come from a
simple stand-in generator until `GENERATOR_BACKEND` points at the real one: `local` runs
on your own machine, `remote` uses a GPU notebook.

**Test it.** The tests never call the language model or a GPU. Some of them read real
scenes, which the second line downloads once from Earth Engine:

```bash
pip install pytest -r backend/requirements-generator.txt
python -m backend.scripts.prebake_ee_data
pytest backend/tests
```

## Where things are

| Folder | What's in it |
| --- | --- |
| `backend/agents/` | The five steps and the loop |
| `backend/critic/` | The four rules, in NumPy |
| `backend/generator/` | Stable Diffusion, the remote GPU version and the stand-in |
| `backend/data_engine/` | Earth Engine, terrain and water detection |
| `backend/experiments/` | The 120 test runs and the search for training sites |
| `src/` | The React app |
| `academic_supplement/` | Results, method and limitations |

Imagery: contains modified Copernicus Sentinel data. Elevation: Copernicus DEM GLO-30.

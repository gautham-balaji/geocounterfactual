import React, { useState, useEffect, useReducer, useRef } from 'react';
import { Sparkles, MapPin, Send, Cpu, CheckCircle2, AlertTriangle,
         FileText, Trees, ShieldCheck, Play } from 'lucide-react';
import { cn, Panel, Button, Badge, Label, Divider } from './ui/primitives';
import Globe3D from './Globe3D';
import SatelliteSlider from './SatelliteSlider';
import MetricsPanel from './MetricsPanel';
import { MOCK_REGIONS } from '../data/mockData';
import { simulateStreaming, checkHealth } from '../services/api';
import XAIOverlay, { XAIToolbar } from './XAIOverlay';
import DiffCanvas from './DiffCanvas';
import AgentTerminal from './AgentTerminal';
import PipelineRail from './PipelineRail';
import CriticVerdicts from './CriticVerdicts';
import { pipelineReducer, IDLE_PIPELINE, PIPELINE_NODES }
  from '../services/pipelineState';
import RegionPicker from './RegionPicker';
import UploadPanel from './UploadPanel';
import { REPLAY, RECORDINGS, pictureToday } from '../services/replay';

// Interventions for an uploaded scene. The region presets name their
// region and carry that region's mock scores, neither of which belongs next
// to someone's own image. Phrased so the deterministic planner parses each.
const UPLOAD_PRESETS = [
  { id: 'up-checkdams', title: 'Series Check-Dams',
    text: 'Build 3 series check-dams along the main dry stream bed.' },
  { id: 'up-farmponds', title: 'Farm Ponds',
    text: 'Dig 5 farm ponds to harvest monsoon runoff for supplemental irrigation.' },
  { id: 'up-contour', title: 'Contour Bunding',
    text: 'Construct contour bunding across the upper slopes.' },
  { id: 'up-afforest', title: 'Upland Afforestation',
    text: 'Afforest 100 hectares of degraded upland with native dryland species.' },
];

// The public copy has no server. It offers the runs it has recordings of.
const REGIONS = REPLAY
  ? MOCK_REGIONS.filter((r) => RECORDINGS.some((run) => run.region_id === r.id))
  : MOCK_REGIONS;

const SPECTRAL_LABEL = { multispectral: 'Multispectral', rgb_nir: 'RGB + NIR',
                         rgb: 'RGB only' };

export default function SimulatorView({ activeRegionId, setActiveRegionId, onLogsChange }) {
  const selectedRegion = REGIONS.find(r => r.id === activeRegionId) || REGIONS[0];
  const regionPresets = REPLAY ? RECORDINGS : selectedRegion.presets;
  const [selectedPresetId, setSelectedPresetId] = useState(regionPresets[0]?.id || 'checkdams');
  const [inputText, setInputText] = useState(regionPresets[0]?.text || '');
  const [activeLayer, setActiveLayer] = useState('optical');

  const [isSimulating, setIsSimulating] = useState(false);
  const [simStep, setSimStep] = useState(0); // 6 once a run has completed
  // Live run state folded from the stream: which node is running, which
  // pass, and every critic verdict as it lands.
  const [pipeline, dispatchPipeline] = useReducer(pipelineReducer,
                                                  IDLE_PIPELINE);
  const [result, setResult] = useState(null);
  const [runError, setRunError] = useState(null);
  const [backend, setBackend] = useState({ online: false });
  const [logs, setLogs] = useState([]);

  // Scenes uploaded this session, newest first, and the one targeted (null
  // when a catalogue region is the target).
  const [uploads, setUploads] = useState([]);
  const [uploadId, setUploadId] = useState(null);
  const selectedUpload = uploads.find((u) => u.upload_id === uploadId) ?? null;

  // Free-roam target picked off the globe. Null means "a pilot zone is
  // selected"; anything else is an unverified location.
  const [freeTarget, setFreeTarget] = useState(null);

  // xAI overlay state
  const [activeOverlays, setActiveOverlays] = useState(new Set());
  const [overlayOpacity, setOverlayOpacity] = useState(0.85);
  const [amplify, setAmplify] = useState(false);
  const [gain, setGain] = useState(6);
  const [blink, setBlink] = useState(false);
  const [loupe, setLoupe] = useState(false);

  const toggleOverlay = (id) => setActiveOverlays((prev) => {
    const next = new Set(prev);
    next.has(id) ? next.delete(id) : next.add(id);
    return next;
  });

  // Only verified pilot zones can be simulated: the backend has a curated
  // bbox, CRS and baseline window for each, and nothing else. Free-roam
  // exploration stays available, it just cannot arm a run.
  const targetIsVerified = freeTarget === null;

  // Probe once so the banner can say honestly whether the numbers on screen
  // came from the pipeline or from mock data.
  useEffect(() => {
    let cancelled = false;
    checkHealth().then((h) => { if (!cancelled) setBackend(h); });
    return () => { cancelled = true; };
  }, []);

  // Drop stale output when the target changes, or the panel keeps showing
  // another region's imagery and metrics next to the new region's name.
  useEffect(() => {
    setResult(null);
    setLogs([]);
    setActiveOverlays(new Set());
    setSimStep(0);
    dispatchPipeline({ type: 'reset' });
    onLogsChange?.([]);
  }, [activeRegionId]);

  const presets = selectedUpload ? UPLOAD_PRESETS : regionPresets;
  const activePreset = presets.find(p => p.id === selectedPresetId) || presets[0];

  // What the imagery describes. An upload has no catalogue entry, so the
  // slider's coordinate readout comes from its own bbox.
  const sceneRegion = selectedUpload
    ? { name: selectedUpload.filename,
        lat: ((selectedUpload.bbox[1] + selectedUpload.bbox[3]) / 2).toFixed(4),
        lng: ((selectedUpload.bbox[0] + selectedUpload.bbox[2]) / 2).toFixed(4) }
    : selectedRegion;

  // Leaving one target for another must clear what the old one produced.
  // The activeRegionId effect covers region changes; switching between a
  // region and an upload may leave that id unchanged, so clear here too.
  const clearOutput = () => {
    setResult(null);
    setRunError(null);
    setLogs([]);
    setActiveOverlays(new Set());
    setSimStep(0);
    dispatchPipeline({ type: 'reset' });
    onLogsChange?.([]);
  };

  const handleSelectUpload = (id) => {
    if (id === uploadId) return;
    clearOutput();
    setFreeTarget(null);
    setUploadId(id);
    setSelectedPresetId(UPLOAD_PRESETS[0].id);
    setInputText(UPLOAD_PRESETS[0].text);
  };

  const handleUploaded = (upload) => {
    setUploads((prev) => [upload,
      ...prev.filter((u) => u.upload_id !== upload.upload_id)]);
    // Selecting it straight away is what the user just asked for.
    clearOutput();
    setFreeTarget(null);
    setUploadId(upload.upload_id);
    setSelectedPresetId(UPLOAD_PRESETS[0].id);
    setInputText(UPLOAD_PRESETS[0].text);
  };

  const handleSelectRegion = (id) => {
    if (uploadId) {
      clearOutput();
      setUploadId(null);
    }
    setFreeTarget(null);
    setActiveRegionId(id);
    const next = MOCK_REGIONS.find((r) => r.id === id);
    if (next && next.presets.length > 0) {
      setSelectedPresetId(next.presets[0].id);
      setInputText(next.presets[0].text);
    }
  };

  const handleSelectPreset = (preset) => {
    // Each recording is its own run, so its result must not sit under another's name.
    if (REPLAY && preset.id !== selectedPresetId) clearOutput();
    setSelectedPresetId(preset.id);
    setInputText(preset.text);
  };

  // On a phone the pictures are below the button, so bring them into view.
  const outputRef = useRef(null);
  const showOutput = () => {
    if (!REPLAY || window.innerWidth >= 1024) return;
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    outputRef.current?.scrollIntoView({ behavior: calm ? 'auto' : 'smooth' });
  };

  const handleRunSimulation = async () => {
    showOutput();
    setIsSimulating(true);
    setSimStep(0);
    setResult(null);
    setRunError(null);
    setLogs([]);
    dispatchPipeline({ type: 'reset' });
    onLogsChange?.([]);

    // Every stream event updates the run state: the server names the node
    // now running and the pass in progress, and the critic's verdicts
    // arrive as they are given rather than in the final payload.
    const collected = [];
    const payload = await simulateStreaming({
      regionId: selectedRegion.id,
      uploadId: selectedUpload?.upload_id ?? null,
      interventionText: inputText,
      targetYears: 5,
      onNode: (event) => {
        if (event.logs?.length) {
          collected.push(...event.logs);
          setLogs([...collected]);
          onLogsChange?.([...collected]);
        }
        dispatchPipeline({ type: 'event', event });
      },
    });
    dispatchPipeline({ type: 'finish' });

    // An uploaded scene never falls back to mock data; say what failed.
    if (payload.error) {
      setRunError(payload.error);
      setIsSimulating(false);
      return;
    }
    setResult(payload);
    if (payload.execution_logs?.length) {
      setLogs(payload.execution_logs);
      onLogsChange?.(payload.execution_logs);
    }
    // Surface the critic's rejection immediately -- it is the single most
    // informative overlay and the reason the loop exists.
    if (payload.overlay_stats?.rejection_px > 0) {
      setActiveOverlays(new Set(['rejection', 'footprint']));
    } else if (payload.overlays) {
      // Show the water a dam would hold, which is hard to spot without it.
      const water = payload.overlay_stats?.impoundment_px > 0;
      setActiveOverlays(new Set(water ? ['footprint', 'impoundment'] : ['footprint']));
    }
    setSimStep(6);
    setIsSimulating(false);

  };

  return (
    <div className="space-y-6">
      {/* Region header */}
      <div className="flex flex-wrap items-baseline justify-between gap-x-10 gap-y-3 pb-5 border-b border-line">
        <div className="flex items-baseline gap-3 min-w-0">
          <h2 className="text-h2 font-medium text-ink-primary truncate">
            {selectedUpload ? selectedUpload.filename : selectedRegion.name}
          </h2>
          <span className="text-label text-ink-tertiary truncate">
            {selectedUpload ? 'Uploaded scene' : selectedRegion.state}
          </span>
        </div>

        <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2">
          {(selectedUpload ? [
            ['CRS', selectedUpload.crs],
            ['Size', `${selectedUpload.shape[0]}x${selectedUpload.shape[1]} px`],
            ['Bands', SPECTRAL_LABEL[selectedUpload.spectral_mode]
              ?? selectedUpload.spectral_mode],
            ['Rules', selectedUpload.critic_rules_evaluated.join(' ')],
          ] : REPLAY ? [
            ['Recorded', new Date(activePreset.recorded_at).toLocaleDateString('en-GB',
              { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' })],
            ['Took', `${activePreset.seconds} s`],
            ['Passes', activePreset.passes],
          ] : [
            ['Zone', selectedRegion.climateZone],
            ['NDVI', selectedRegion.baselineMetrics.ndvi],
            ['Built-up', selectedRegion.baselineMetrics.builtUp ?? 'n/a'],
            ['Rain', selectedRegion.baselineMetrics.rainfall],
          ]).map(([label, value]) => (
            <div key={label} className="flex items-baseline gap-2">
              <Label>{label}</Label>
              <span className="font-mono text-label text-ink-secondary">{value}</span>
            </div>
          ))}
        </div>
      </div>

      {/* Main Grid: Left Control Panel vs Right Visual Output */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 xl:gap-10 items-start">
        {/* Left Column (5/12): 3D Globe + Intervention Input Panel */}
        <div className="lg:col-span-5 space-y-6">
          {/* 3D Interactive Rotating Earth Globe */}
          {!REPLAY && (
            <Globe3D
              regions={REGIONS}
              selectedRegionId={selectedUpload ? null : activeRegionId}
              freeTarget={freeTarget}
              onPickTarget={(t) => setFreeTarget(t)}
              onSelectRegion={handleSelectRegion}
            />
          )}

          {/* Target status: free navigation is always allowed, simulation is
              not. Saying exactly why is better than a dead button. */}
          <div className={cn(
            'rounded-lg border px-3.5 py-2.5 flex items-start gap-2.5',
            targetIsVerified
              ? 'border-line bg-surface-1'
              : 'border-caution/30 bg-caution/5',
          )}>
            {targetIsVerified && selectedUpload ? (
              <>
                <CheckCircle2 className="w-4 h-4 text-positive shrink-0 mt-0.5" strokeWidth={1.75} />
                <div className="min-w-0">
                  <div className="text-label text-ink-primary">Uploaded scene, prepared</div>
                  <div className="text-micro text-ink-tertiary mt-0.5 leading-relaxed">
                    On the 10 m grid with Copernicus terrain. Judged on{' '}
                    {selectedUpload.critic_rules_evaluated.join(', ')}.
                  </div>
                  {Object.entries(selectedUpload.critic_rules_disabled || {}).map(
                    ([rule, why]) => (
                      <div key={rule} className="text-micro text-caution mt-1 leading-relaxed">
                        {rule} not judged: {why}.
                      </div>
                    ))}
                </div>
              </>
            ) : targetIsVerified ? (
              <>
                <CheckCircle2 className="w-4 h-4 text-positive shrink-0 mt-0.5" strokeWidth={1.75} />
                <div>
                  <div className="text-label text-ink-primary">
                    {REPLAY ? 'Real runs, played back' : 'Verified zone'}
                  </div>
                  <div className="text-micro text-ink-tertiary mt-0.5 leading-relaxed">
                    {REPLAY
                      ? 'New runs need a GPU, so this page has no server. The pictures, scores and messages are as recorded. Only the waiting is shortened.'
                      : 'Baseline, DEM and cloud-free window on file.'}
                  </div>
                </div>
              </>
            ) : (
              <>
                <AlertTriangle className="w-4 h-4 text-caution shrink-0 mt-0.5" strokeWidth={1.75} />
                <div className="flex-1">
                  <div className="text-label text-caution">Unverified target</div>
                  <div className="text-micro text-ink-tertiary mt-1 leading-relaxed">
                    {freeTarget.lat.toFixed(3)}°, {freeTarget.lng.toFixed(3)}° has no calibrated baseline.
                    Explore freely. Simulation is restricted to the
                    {MOCK_REGIONS.length} verified watersheds.
                  </div>
                  <button
                    onClick={() => setFreeTarget(null)}
                    className="mt-2.5 px-2.5 h-7 rounded-md bg-surface-2 hover:bg-surface-3 text-ink-secondary hover:text-ink-primary text-micro border border-line transition-colors duration-150"
                  >
                    Reset target
                  </button>
                </div>
              </>
            )}
          </div>

          {!REPLAY && (
            <>
              <RegionPicker
                regions={REGIONS}
                selectedId={selectedUpload ? null : activeRegionId}
                onSelect={handleSelectRegion}
                disabled={isSimulating}
              />

              <UploadPanel
                uploads={uploads}
                selectedId={uploadId}
                onUploaded={handleUploaded}
                onSelect={handleSelectUpload}
                disabled={isSimulating}
                backendOnline={backend.online}
              />
            </>
          )}

          {/* Intervention Input Box & Preset Buttons */}
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Send className="w-3.5 h-3.5 text-ink-tertiary" strokeWidth={1.75} />
                <Label>Intervention</Label>
              </div>
            </div>

            {/* Prompt Textarea */}
            <div className="relative">
              <textarea
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                rows={REPLAY ? 3 : 2}
                readOnly={REPLAY}
                aria-label="Intervention"
                placeholder="e.g. Build 3 check-dams along the main stream bed"
                className="w-full rounded-lg bg-surface-2 border border-line hover:border-line-strong focus:border-accent focus:outline-none p-3.5 text-body text-ink-primary placeholder-ink-tertiary resize-none transition-colors duration-150"
              />
              {!REPLAY && (
                <div className="absolute bottom-3 right-3 font-mono text-micro text-ink-tertiary">
                  {inputText.length} chars
                </div>
              )}
            </div>

            {/* Presets List */}
            <div className="space-y-2">
              <Label>{REPLAY ? 'Recorded runs' : 'Presets'}</Label>
              <div className="space-y-1.5">
                {presets.map((preset) => {
                  const isSelected = preset.id === selectedPresetId;
                  return (
                    <button
                      key={preset.id}
                      onClick={() => handleSelectPreset(preset)}
                      className={cn(
                        'w-full text-left px-3 py-2.5 rounded-lg flex items-start justify-between gap-3',
                        'transition-colors duration-150',
                        isSelected
                          ? 'bg-accent-subtle'
                          : 'hover:bg-surface-2',
                      )}
                    >
                      <div>
                        <div className="text-label text-ink-primary">{preset.title}</div>
                        <div className="text-micro text-ink-tertiary line-clamp-1 mt-0.5">{preset.text}</div>
                      </div>
                      {preset.metricsDelta && (
                        <span className="font-mono text-micro text-ink-tertiary shrink-0 mt-0.5">
                          {preset.metricsDelta.plausibilityScore}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Run Simulation Action Button */}
            <Button
              variant="primary"
              size="lg"
              className="w-full"
              onClick={handleRunSimulation}
              disabled={isSimulating || !inputText.trim() || !targetIsVerified}
              title={!targetIsVerified
                ? 'Simulation is restricted to verified pilot watersheds'
                : undefined}
              icon={isSimulating ? undefined : !targetIsVerified ? AlertTriangle : REPLAY ? Play : Sparkles}
            >
              {isSimulating ? (
                <>
                  <span className="w-3.5 h-3.5 border-2 border-current border-t-transparent rounded-full animate-spin" />
                  Running
                </>
              ) : !targetIsVerified ? (
                'Select a verified zone'
              ) : (
                REPLAY ? 'Replay this run' : 'Run simulation'
              )}
            </Button>

            {runError && !isSimulating && (
              <div className="flex items-start gap-2.5 rounded-lg border border-critical/30 bg-critical/5 px-3.5 py-2.5">
                <AlertTriangle className="w-4 h-4 text-critical shrink-0 mt-0.5" strokeWidth={1.75} />
                <div className="min-w-0">
                  <div className="text-label text-critical">Simulation failed</div>
                  <div className="text-micro text-ink-secondary mt-0.5 leading-relaxed break-words">
                    {runError}
                  </div>
                </div>
              </div>
            )}

            {/* Live pipeline strip: the node RUNNING now (named by the
                server's routing, not inferred from the last log line), one
                segment per agent, and the critic pass in progress. */}
            {isSimulating && (() => {
              const node = PIPELINE_NODES.find((n) => n.id === pipeline.active);
              const NODE_ICON = { input_handler: FileText, planner: MapPin,
                                  dynamics: Trees, generator: Cpu,
                                  critic: ShieldCheck };
              const Icon = node ? NODE_ICON[node.id] : null;
              return (
                <div className="p-4 rounded-lg bg-surface-2 border border-line space-y-3">
                  <div className="flex items-center justify-between">
                    <Label>Pipeline</Label>
                    {pipeline.pass > 0 && (
                      <span className="font-mono text-micro text-ink-secondary tabular-nums">
                        pass {pipeline.pass} / {pipeline.maxIterations}
                      </span>
                    )}
                  </div>
                  <div className="grid grid-cols-5 gap-1" aria-hidden="true">
                    {PIPELINE_NODES.map((n) => (
                      <div
                        key={n.id}
                        className={cn(
                          'h-1 rounded-full transition-colors duration-500',
                          n.id === pipeline.active
                            ? 'bg-accent motion-safe:animate-pulse'
                            : pipeline.completed.includes(n.id)
                              ? 'bg-positive/70' : 'bg-surface-3')}
                      />
                    ))}
                  </div>
                  <div className="text-label min-h-[1.25rem]">
                    {node ? (
                      <span className="flex items-center gap-2 min-w-0">
                        <Icon className="w-3.5 h-3.5 text-accent-soft shrink-0" strokeWidth={1.75} />
                        <span className="truncate">
                          <span className="text-ink-primary">{node.agent}</span>
                          <span className="text-ink-tertiary"> · {node.doing}</span>
                        </span>
                      </span>
                    ) : (
                      <span className="text-ink-tertiary">Starting</span>
                    )}
                  </div>
                </div>
              );
            })()}
          </div>
        </div>

        {/* Right Column (7/12): Satellite Slider + xAI + live terminal */}
        <div ref={outputRef} className="lg:col-span-7 space-y-6 scroll-mt-20">
          {/* Before & After Satellite Image Slider */}
          <SatelliteSlider
            imagery={result?.imagery ?? null}
            region={sceneRegion}
            preview={selectedUpload && !result
              ? { src: selectedUpload.preview_url,
                  label: 'Uploaded scene · not yet simulated' }
              : REPLAY && !result
                ? { src: pictureToday(activePreset.id), label: 'The valley today, from Sentinel-2' }
                : null}
            activePreset={activePreset}
            activeLayer={activeLayer}
            setActiveLayer={setActiveLayer}
            blink={blink}
            loupe={loupe}
          >
            <XAIOverlay
              overlays={result?.overlays}
              active={activeOverlays}
              opacity={overlayOpacity}
            />
            <DiffCanvas
              beforeSrc={result?.imagery?.optical?.before}
              afterSrc={result?.imagery?.optical?.after}
              gain={gain}
              visible={amplify && Boolean(result?.imagery)}
            />
          </SatelliteSlider>

          <XAIToolbar
            overlays={result?.overlays}
            stats={result?.overlay_stats}
            active={activeOverlays}
            onToggle={toggleOverlay}
            opacity={overlayOpacity}
            onOpacity={setOverlayOpacity}
            amplify={amplify}
            onAmplify={() => setAmplify((v) => !v)}
            gain={gain}
            onGain={setGain}
            blink={blink}
            onBlink={() => setBlink((v) => !v)}
            loupe={loupe}
            onLoupe={() => setLoupe((v) => !v)}
          />

          {/* Command-center side-by-side: the agent stream sits next to the
              imagery, so the Critic's rejection and the pixels it rejected
              are visible in one glance instead of on separate tabs. */}
          <div className="grid grid-cols-1 xl:grid-cols-5 gap-6 items-start">
            <div className="xl:col-span-2 space-y-4">
              <PipelineRail pipeline={pipeline} isRunning={isSimulating} />
              <CriticVerdicts
                verdicts={pipeline.verdicts}
                isRunning={isSimulating}
                replay={pipeline.replay}
              />
            </div>
            <div className="xl:col-span-3">
              <AgentTerminal
                logs={logs}
                isLive={logs.length > 0}
                isRunning={isSimulating}
                heightClass="h-[300px]"
                title="AGENT CHATTER"
              />
            </div>
          </div>

          {/* Metrics & Physical Plausibility Audit Panel */}
          {(result || (!selectedUpload && !REPLAY)) && (
          <MetricsPanel
            selectedRegion={selectedRegion}
            activePreset={activePreset}
            simulationResult={simStep === 6}
            liveResult={result}
          />
          )}
        </div>
      </div>
    </div>
  );
}

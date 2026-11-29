import { useState, type FormEvent } from "react";
import { Eye, Plus, Sparkles, Trash2 } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ReadinessBadge } from "@/components/shared/ReadinessBadge";
import { Badge } from "@/components/ui/Badge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { ErrorPanel } from "@/components/ui/StatePanel";
import {
  useDraftPlanMutation,
  useDraftPreviewMutation,
  useEnvironments,
  useFlags,
  useProjects,
} from "@/hooks/useExperimentOps";
import { useWorkspace } from "@/hooks/useWorkspace";
import type { DraftVariantInput, ExperimentDraftRequest } from "@/types/api";

export function BuilderPage() {
  const navigate = useNavigate();
  const { selectedProjectId, selectedEnvironmentId } = useWorkspace();
  const [name, setName] = useState("");
  const [objective, setObjective] = useState("");
  const [hypothesis, setHypothesis] = useState("");
  const [project, setProject] = useState(selectedProjectId ?? "");
  const [environment, setEnvironment] = useState(selectedEnvironmentId ?? "");
  const [featureKey, setFeatureKey] = useState("");
  const [variants, setVariants] = useState<DraftVariantInput[]>([]);

  const projects = useProjects();
  const environments = useEnvironments(project || null);
  const flags = useFlags(environment || null);
  const draftPreviewMutation = useDraftPreviewMutation();
  const draftMutation = useDraftPlanMutation();

  const selectedFlag = flags.data?.flags.find((f) => f.name === featureKey) ?? null;

  const addVariant = () => {
    setVariants((prev) => [
      ...prev,
      { key: "", role: prev.length === 0 ? "control" : "treatment", value: "", allocation: undefined },
    ]);
  };

  const removeVariant = (idx: number) => {
    setVariants((prev) => prev.filter((_, i) => i !== idx));
  };

  const buildDraftPayload = (): ExperimentDraftRequest => {
    const suppliedVariants = variants
      .filter((v) => v.key?.trim())
      .map((v) => ({
        key: v.key?.trim(),
        role: v.role,
        value: v.value === "" ? undefined : v.value,
        allocation: v.allocation,
      }));
    return {
      request: objective.trim(),
      provided_specification: {
        name: name.trim() || undefined,
        hypothesis: hypothesis.trim() || undefined,
        project: project || undefined,
        environment: environment || undefined,
        feature_key: featureKey || undefined,
        feature_id: selectedFlag?.id || undefined,
        variants: suppliedVariants.length > 0 ? suppliedVariants : undefined,
      },
    };
  };

  const handlePreview = async () => {
    if (!objective.trim()) return;
    await draftPreviewMutation.mutateAsync(buildDraftPayload());
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!objective.trim()) return;
    const saved = await draftMutation.mutateAsync(buildDraftPayload());
    navigate(`/plans?planId=${saved.id}`);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">
          Experiment Builder
        </h1>
        <p className="mt-1 text-xs text-zinc-400">
          Gemini drafts provenance-aware specifications; deterministic rules validate readiness. Drafting never approves or executes.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader
            title="Experiment Intent & Specification"
            description="Preview statelessly via POST /api/v1/experiments/draft, or persist an immutable v1 plan via POST /api/v1/experiments/drafts."
          />
          <CardBody className="space-y-4 text-xs">
            <div>
              <label className="block font-medium text-zinc-300">
                Natural-language Objective <span className="text-rose-400">*</span>
              </label>
              <textarea
                required
                rows={3}
                value={objective}
                onChange={(e) => setObjective(e.target.value)}
                placeholder="Describe what you want to test, target metric, and desired split..."
                className="mt-1.5 w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-violet-500 focus:outline-none"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="block font-medium text-zinc-300">Experiment Name</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Optional title"
                  className="mt-1.5 h-9 w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-violet-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block font-medium text-zinc-300">Hypothesis</label>
                <input
                  type="text"
                  value={hypothesis}
                  onChange={(e) => setHypothesis(e.target.value)}
                  placeholder="Expected causal impact"
                  className="mt-1.5 h-9 w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-violet-500 focus:outline-none"
                />
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              <div>
                <label className="block font-medium text-zinc-300">Project</label>
                <select
                  value={project}
                  onChange={(e) => {
                    setProject(e.target.value);
                    setEnvironment("");
                    setFeatureKey("");
                  }}
                  className="mt-1.5 h-9 w-full rounded-md border border-zinc-800 bg-zinc-950 px-2.5 text-xs text-zinc-100 focus:border-violet-500 focus:outline-none"
                >
                  <option value="">Unspecified</option>
                  {projects.data?.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-medium text-zinc-300">Environment</label>
                <select
                  value={environment}
                  onChange={(e) => {
                    setEnvironment(e.target.value);
                    setFeatureKey("");
                  }}
                  disabled={!project}
                  className="mt-1.5 h-9 w-full rounded-md border border-zinc-800 bg-zinc-950 px-2.5 text-xs text-zinc-100 focus:border-violet-500 focus:outline-none disabled:opacity-50"
                >
                  <option value="">Unspecified</option>
                  {environments.data?.map((env) => (
                    <option key={env.id} value={env.id}>
                      {env.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-medium text-zinc-300">Feature</label>
                <select
                  value={featureKey}
                  onChange={(e) => setFeatureKey(e.target.value)}
                  disabled={!environment}
                  className="mt-1.5 h-9 w-full rounded-md border border-zinc-800 bg-zinc-950 px-2.5 text-xs text-zinc-100 focus:border-violet-500 focus:outline-none disabled:opacity-50"
                >
                  <option value="">Unspecified</option>
                  {flags.data?.flags.map((f) => (
                    <option key={f.id} value={f.name}>
                      {f.name} ({f.type || "STANDARD"})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between">
                <label className="font-medium text-zinc-300">
                  Proposed Variants (Optional — allocations are proposed values, not verified facts)
                </label>
                <button
                  type="button"
                  onClick={addVariant}
                  className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800"
                >
                  <Plus className="h-3 w-3" /> Add Proposed Variant
                </button>
              </div>
              <div className="mt-2 space-y-2">
                {variants.length === 0 && (
                  <p className="rounded-md border border-zinc-800/70 bg-zinc-950/40 px-3 py-2 text-[11px] text-zinc-500">
                    No variants supplied. Gemini will extract only explicitly stated variants from your objective without inventing allocations.
                  </p>
                )}
                {variants.map((variant, idx) => (
                  <div
                    key={idx}
                    className="grid grid-cols-12 items-center gap-2 rounded-md border border-zinc-800/80 bg-zinc-950/60 p-2"
                  >
                    <input
                      type="text"
                      value={variant.key ?? ""}
                      onChange={(e) => {
                        const val = e.target.value;
                        setVariants((prev) =>
                          prev.map((item, i) => (i === idx ? { ...item, key: val } : item)),
                        );
                      }}
                      placeholder="key"
                      className="col-span-3 h-8 rounded border border-zinc-800 bg-zinc-900 px-2 text-xs text-zinc-100"
                    />
                    <select
                      value={variant.role ?? "treatment"}
                      onChange={(e) => {
                        const role = e.target.value as "control" | "treatment";
                        setVariants((prev) =>
                          prev.map((item, i) => (i === idx ? { ...item, role } : item)),
                        );
                      }}
                      className="col-span-3 h-8 rounded border border-zinc-800 bg-zinc-900 px-2 text-xs text-zinc-100"
                    >
                      <option value="control">control</option>
                      <option value="treatment">treatment</option>
                    </select>
                    <input
                      type="text"
                      value={String(variant.value ?? "")}
                      onChange={(e) => {
                        const val = e.target.value;
                        setVariants((prev) =>
                          prev.map((item, i) => (i === idx ? { ...item, value: val } : item)),
                        );
                      }}
                      placeholder="value"
                      className="col-span-3 h-8 rounded border border-zinc-800 bg-zinc-900 px-2 text-xs text-zinc-100"
                    />
                    <input
                      type="number"
                      min={0}
                      max={100}
                      placeholder="%"
                      value={variant.allocation ?? ""}
                      onChange={(e) => {
                        const raw = e.target.value;
                        const allocation = raw === "" ? undefined : Number(raw);
                        setVariants((prev) =>
                          prev.map((item, i) => (i === idx ? { ...item, allocation } : item)),
                        );
                      }}
                      className="col-span-2 h-8 rounded border border-zinc-800 bg-zinc-900 px-2 text-xs text-zinc-100"
                    />
                    <button
                      type="button"
                      onClick={() => removeVariant(idx)}
                      aria-label="Remove variant"
                      className="col-span-1 flex h-8 items-center justify-center rounded text-zinc-500 hover:text-rose-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>

            {selectedFlag && (
              <div className="rounded-md border border-zinc-800/80 bg-zinc-950/60 p-3 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-medium text-zinc-200">
                    Flagsmith Feature: {selectedFlag.name} (#{selectedFlag.id})
                  </span>
                  <Badge variant={selectedFlag.type === "MULTIVARIATE" ? "violet" : "neutral"}>
                    {selectedFlag.type || "STANDARD"}
                  </Badge>
                </div>
                {selectedFlag.multivariate_options && selectedFlag.multivariate_options.length > 0 ? (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {selectedFlag.multivariate_options.map((opt) => (
                      <span
                        key={opt.id}
                        className="rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 font-mono text-zinc-300"
                      >
                        {opt.key || `#${opt.id}`}: {String(opt.value)} ({opt.default_allocation ?? 0}%)
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="mt-1 text-zinc-500">No multivariate options currently configured.</p>
                )}
              </div>
            )}

            {draftPreviewMutation.isError && (
              <ErrorPanel
                title="Draft preview failed"
                message={draftPreviewMutation.error.message}
              />
            )}

            {draftMutation.isError && (
              <ErrorPanel
                title="Draft generation failed"
                message={draftMutation.error.message}
              />
            )}

            <div className="flex flex-wrap items-center justify-end gap-3 border-t border-zinc-800/80 pt-4">
              <button
                type="button"
                onClick={handlePreview}
                disabled={draftPreviewMutation.isPending || draftMutation.isPending || !objective.trim()}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-900 px-3.5 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
              >
                <Eye className="h-3.5 w-3.5" />
                {draftPreviewMutation.isPending ? "Previewing..." : "Preview Draft (POST /draft)"}
              </button>
              <button
                type="submit"
                disabled={draftMutation.isPending || draftPreviewMutation.isPending || !objective.trim()}
                className="inline-flex items-center gap-1.5 rounded-md border border-violet-500/40 bg-violet-600 px-4 py-2 text-xs font-medium text-white hover:bg-violet-500 disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {draftMutation.isPending ? "Generating & Validating..." : "Draft & Persist Plan"}
              </button>
            </div>
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Safety Boundaries" description="Non-negotiable platform guarantees." />
          <CardBody className="space-y-3 text-xs text-zinc-400">
            <div className="rounded-md border border-zinc-800/80 bg-zinc-900/40 p-3">
              <Badge variant="violet">AI Proposes Only</Badge>
              <p className="mt-2 leading-relaxed">
                Gemini cannot approve plans, fabricate Flagsmith metrics, or trigger execution.
              </p>
            </div>
            <div className="rounded-md border border-zinc-800/80 bg-zinc-900/40 p-3">
              <Badge variant="amber">Warehouse UNKNOWN</Badge>
              <p className="mt-2 leading-relaxed">
                Without a verified warehouse integration, deterministic validation keeps warehouse readiness <span className="font-mono text-zinc-200">UNKNOWN</span>.
              </p>
            </div>
          </CardBody>
        </Card>
      </form>

      {draftPreviewMutation.data && (
        <Card>
          <CardHeader
            title="Stateless Draft & Validation Preview"
            description="Returned by POST /api/v1/experiments/draft without persisting to PostgreSQL."
          />
          <CardBody className="space-y-4 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <ReadinessBadge status={draftPreviewMutation.data.planning.validation?.readiness} />
              <Badge variant="amber">
                Warehouse: {draftPreviewMutation.data.planning.validation?.warehouse_status ?? "UNKNOWN"}
              </Badge>
              <Badge variant="neutral">
                Model: {draftPreviewMutation.data.generation.model} ({draftPreviewMutation.data.generation.duration_ms} ms)
              </Badge>
            </div>

            {draftPreviewMutation.data.planning.validation?.summary && (
              <p className="text-zinc-300">{draftPreviewMutation.data.planning.validation.summary}</p>
            )}

            {draftPreviewMutation.data.missing_information.length > 0 && (
              <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3">
                <p className="font-medium text-amber-200">Missing Information</p>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {draftPreviewMutation.data.missing_information.map((field) => (
                    <span
                      key={field}
                      className="rounded border border-amber-500/20 bg-amber-500/10 px-2 py-0.5 font-mono text-[11px] text-amber-200"
                    >
                      {field}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {(draftPreviewMutation.data.planning.validation?.blocking_reasons?.length ?? 0) > 0 && (
              <div className="rounded-md border border-rose-500/25 bg-rose-500/5 p-3">
                <p className="font-medium text-rose-200">Blocking Reasons</p>
                <ul className="mt-1.5 list-disc space-y-1 pl-4 text-rose-300/90">
                  {draftPreviewMutation.data.planning.validation?.blocking_reasons?.map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              </div>
            )}

            {draftPreviewMutation.data.clarification_questions.length > 0 && (
              <div className="rounded-md border border-zinc-800/80 bg-zinc-900/40 p-3">
                <p className="font-medium text-zinc-200">Clarification Questions</p>
                <ul className="mt-1.5 list-disc space-y-1 pl-4 text-zinc-400">
                  {draftPreviewMutation.data.clarification_questions.map((q) => (
                    <li key={q}>{q}</li>
                  ))}
                </ul>
              </div>
            )}
          </CardBody>
        </Card>
      )}
    </div>
  );
}

/**
 * Rule builder (CV-FR-80/81/86) for `/rules/new` (optionally `?template=key` or a natural-language
 * draft in router state) and `/rules/:ruleId`. Live description + validation via debounced
 * `POST /rules/validate`; local validation mirrors the backend for instant field errors.
 */
import { useEffect, useMemo, useReducer, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useCameras } from '@/api/cameras';
import { useCreateRule, useDeleteRule, useRule, useRuleCatalog, useUpdateRule } from '@/api/rules';
import type { Rule, RuleCatalog } from '@/api/types';
import { useZones } from '@/api/zones';
import { useLanguage } from '@/app/language';
import { useStoreContext } from '@/app/StoreProvider';
import { useStaffRoles } from '@/app/useStaffRoles';
import { useMe } from '@/auth/MeProvider';
import { InfoTip } from '@/components/misc';
import { MultiSelect } from '@/components/MultiSelect';
import { Badge, SeverityBadge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { Banner, ErrorState, InlineError, SkeletonBlock } from '@/components/ui/Feedback';
import { Checkbox, Field, Input, SegmentedControl, Select, Switch, Textarea } from '@/components/ui/Form';
import { Card, PageHeader } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { ACTIVITY_THRESHOLD_VALUES, RULE_LIMITS, SEVERITIES, type RuleSpec, type ScheduleMode, type Severity, type ZoneType } from '@/contracts';
import { weekdayName } from '@/lib/format';
import {
  actionTargetError,
  completeRuleSpec,
  createDefaultRuleSpec,
  describeRule,
  findMetric,
  joinSeconds,
  metricLabel,
  metricsForSubject,
  operatorsForMetric,
  specFromTemplate,
  splitSeconds,
  validateRuleSpec,
} from '@/lib/ruleBuilder';
import { NaturalLanguageBox } from './NaturalLanguageBox';
import {
  allowedZoneTypes,
  editorReducer,
  indexedIssues,
  isPositiveBool,
  issuesFor,
  pickRuleSpec,
  prepareSpecForSave,
  readNlDraft,
  scopeDimensions,
  sectionDomId,
  specFingerprint,
  visibleIssues,
  windowKind,
  type EditorState,
  type NlDraft,
} from './ruleEditorState';
import { issueMessage, metricHelp, operatorLabel, targetErrorMessage, targetHelp, targetPlaceholder, unitLabel } from './ruleMessages';
import { canManageRule } from './rulesListLogic';
import { useRuleValidation } from './useRuleValidation';
import './rule-editor.css';

export default function RuleEditorPage() {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const { ruleId } = useParams<{ ruleId: string }>();
  const [params] = useSearchParams();
  const location = useLocation();
  const catalog = useRuleCatalog();
  const rule = useRule(ruleId);
  const nlDraft = useMemo(() => readNlDraft(location.state), [location.state]);
  const templateKey = params.get('template');

  const crumbs = [{ label: t('nav.rules'), to: '/rules' }, { label: ruleId ? (rule.data?.name ?? t('common.loading')) : t('rules.editor.newTitle') }];
  if (catalog.isLoading || (ruleId && rule.isLoading)) {
    return (
      <>
        <PageHeader title={ruleId ? t('rules.editor.editTitle') : t('rules.editor.newTitle')} breadcrumbs={crumbs} />
        <Card>
          <SkeletonBlock lines={8} />
        </Card>
      </>
    );
  }
  const failed = !catalog.data ? catalog : ruleId && !rule.data ? rule : null;
  if (failed || !catalog.data) {
    return (
      <>
        <PageHeader title={t('nav.rules')} breadcrumbs={crumbs} />
        <Card>
          <ErrorState error={failed?.error} onRetry={() => void failed?.refetch()} />
        </Card>
      </>
    );
  }

  let initial: EditorState;
  if (rule.data) initial = { spec: pickRuleSpec(rule.data), scopeKind: rule.data.store_id === null ? 'org' : 'store' };
  else if (nlDraft) initial = { spec: completeRuleSpec(nlDraft.response.rule), scopeKind: 'store' };
  else {
    const tpl = templateKey ? catalog.data.templates.find((x) => x.key === templateKey) : undefined;
    initial = { spec: tpl ? specFromTemplate(tpl, lang) : createDefaultRuleSpec(), scopeKind: 'store' };
  }
  return <RuleEditor key={ruleId ?? nlDraft?.id ?? templateKey ?? 'new'} catalog={catalog.data} rule={rule.data ?? null} initial={initial} nlDraft={nlDraft} crumbs={crumbs} />;
}

function RuleEditor({
  catalog,
  rule,
  initial,
  nlDraft,
  crumbs,
}: {
  catalog: RuleCatalog;
  rule: Rule | null;
  initial: EditorState;
  nlDraft: NlDraft | null;
  crumbs: { label: string; to?: string }[];
}) {
  const { t } = useTranslation();
  const { lang } = useLanguage();
  const navigate = useNavigate();
  const toast = useToast();
  const { can, me } = useMe();
  const { storeId, store } = useStoreContext();
  const [state, dispatch] = useReducer(editorReducer, initial);
  const [applied, setApplied] = useState<NlDraft | null>(nlDraft);
  const [submitted, setSubmitted] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const create = useCreateRule();
  const update = useUpdateRule();
  const remove = useDeleteRule();
  const cameras = useCameras(storeId);
  const zones = useZones({ store_id: storeId ?? undefined });
  const { roles } = useStaffRoles(storeId);

  const { spec, scopeKind } = state;
  const metric = findMetric(catalog.metrics, spec.metric);
  const orgManage = me.org_permissions.includes('rules.manage');
  const canManage = rule ? canManageRule(rule, can, orgManage) : can('rules.manage', storeId);
  const readOnly = !canManage;
  const builderCatalog = useMemo(() => ({ metrics: catalog.metrics, flags: catalog.feature_flags }), [catalog]);
  const [baseline, setBaseline] = useState(() => specFingerprint(initial.spec, findMetric(catalog.metrics, initial.spec.metric), initial.scopeKind));
  const dirty = specFingerprint(spec, metric, scopeKind) !== baseline;

  const issues = useMemo(() => validateRuleSpec(spec, metric), [spec, metric]);
  const shown = visibleIssues(issues, submitted);
  const server = useRuleValidation(spec, metric, canManage && issues.length === 0, lang);
  const description = server.status === 'done' && server.result.description ? server.result.description : metric ? describeRule(spec, metric, lang) : '';
  const metricUnavailable = metric?.feature_flag ? catalog.feature_flags[metric.feature_flag] === false : false;

  useEffect(() => {
    if (!dirty) return undefined;
    const onBeforeUnload = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirty]);

  const fieldError = (...fields: Parameters<typeof issuesFor>[1][]) => {
    const list = issuesFor(shown, ...fields);
    return list.length ? list.map((i) => issueMessage(i, t, lang)).join(' ') : undefined;
  };

  const save = () => {
    setSubmitted(true);
    if (issues.length > 0 || !metric || metricUnavailable) return;
    const body = prepareSpecForSave(spec, metric);
    const done = (saved: Rule) => {
      setBaseline(specFingerprint(spec, metric, scopeKind));
      toast.success(rule ? t('rules.editor.updated', { name: saved.name }) : t('rules.editor.created', { name: saved.name }));
      navigate('/rules');
    };
    if (rule) update.mutate({ id: rule.id, body }, { onSuccess: done });
    else create.mutate({ ...body, store_id: scopeKind === 'org' ? null : storeId }, { onSuccess: done });
  };

  const dims = scopeDimensions(spec.subject);
  const zoneTypeOptions = allowedZoneTypes(catalog.zone_types, spec.subject, metric);
  const metricOptions = metricsForSubject(catalog.metrics, spec.subject, catalog.feature_flags);
  const ops = operatorsForMetric(metric);
  const duration = splitSeconds(spec.duration_seconds);
  const cooldown = splitSeconds(spec.cooldown_seconds);
  const saving = create.isPending || update.isPending;

  const header = (
    <PageHeader
      title={rule ? t('rules.editor.editTitle') : t('rules.editor.newTitle')}
      breadcrumbs={crumbs}
      description={rule ? t('rules.editor.versionInfo', { version: rule.version }) : store ? t('rules.editor.forStore', { store: store.name }) : undefined}
    />
  );

  return (
    <>
      {header}
      {readOnly ? (
        <Banner tone="neutral" icon="lock">
          {t('rules.editor.readOnly')}
        </Banner>
      ) : null}
      <div className="split rule-editor mt-3">
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
          noValidate
        >
          <fieldset disabled={readOnly} className="rule-editor__fieldset stack">
            <Card title={t('rules.editor.sections.basics')} id={sectionDomId('basics')}>
              <div className="stack">
                <Field label={t('common.name')} required error={fieldError('name')}>
                  <Input value={spec.name} maxLength={RULE_LIMITS.nameMax} onChange={(e) => dispatch({ type: 'patch', patch: { name: e.target.value } })} />
                </Field>
                <Field label={t('common.description')} error={fieldError('description')}>
                  <Textarea rows={2} value={spec.description ?? ''} maxLength={RULE_LIMITS.descriptionMax} onChange={(e) => dispatch({ type: 'patch', patch: { description: e.target.value || null } })} />
                </Field>
                <Switch label={t('rules.editor.enabled')} checked={spec.enabled} onChange={(v) => dispatch({ type: 'patch', patch: { enabled: v } })} />
              </div>
            </Card>

            <Card title={t('rules.editor.sections.condition')} subtitle={t('rules.editor.conditionHint')} id={sectionDomId('condition')}>
              <div className="form-grid">
                <Field label={t('rules.editor.subject')} error={fieldError('subject')}>
                  <Select value={spec.subject} onChange={(e) => dispatch({ type: 'subject', subject: e.target.value as RuleSpec['subject'], catalog: builderCatalog })}>
                    {catalog.subjects.map((s) => (
                      <option key={s} value={s}>
                        {t(`enums.subject.${s}`)}
                      </option>
                    ))}
                  </Select>
                </Field>
                <div className="field">
                  <div className="row gap-1">
                    <label className="field__label" htmlFor="rule-metric">
                      {t('rules.editor.metric')}
                    </label>
                    {metric ? <InfoTip label={t('rules.editor.metricInfo')}>{metricHelp(metric, t)}</InfoTip> : null}
                  </div>
                  <Select id="rule-metric" value={spec.metric} onChange={(e) => dispatch({ type: 'metric', metric: e.target.value as RuleSpec['metric'], catalog: builderCatalog })} aria-invalid={Boolean(fieldError('metric'))}>
                    {metricOptions.map(({ metric: m, available }) => (
                      <option key={m.key} value={m.key} disabled={!available}>
                        {metricLabel(m, lang)}
                        {m.priority !== 'P0' ? ` (${m.priority})` : ''}
                        {available ? '' : ` — ${t('rules.editor.notAvailable')}`}
                      </option>
                    ))}
                  </Select>
                  {fieldError('metric') ? <div className="field__error">{fieldError('metric')}</div> : null}
                </div>
                <Field label={t('rules.editor.operator')} error={fieldError('operator')}>
                  <Select value={spec.operator} onChange={(e) => metric && dispatch({ type: 'operator', operator: e.target.value as RuleSpec['operator'], metric })}>
                    {ops.map((op) => (
                      <option key={op} value={op}>
                        {operatorLabel(op, catalog, lang, t)}
                      </option>
                    ))}
                  </Select>
                </Field>
                <ThresholdInput spec={spec} metric={metric} error={fieldError('threshold')} onChange={(threshold) => dispatch({ type: 'threshold', threshold })} onBool={(positive) => dispatch({ type: 'boolChoice', positive })} />
              </div>
              {metricUnavailable ? (
                <Banner tone="warning" icon="lock">
                  {t('rules.editor.metricUnavailable')}
                </Banner>
              ) : null}
            </Card>

            <Card title={t('rules.editor.sections.timing')} id={sectionDomId('timing')}>
              <div className="form-grid">
                <DurationField
                  label={t('rules.editor.duration')}
                  hint={t('rules.editor.durationHint')}
                  minutes={duration.minutes}
                  seconds={duration.seconds}
                  error={fieldError('duration_seconds')}
                  onChange={(m, s) => dispatch({ type: 'patch', patch: { duration_seconds: joinSeconds(m, s) } })}
                />
                <DurationField
                  label={t('rules.editor.cooldown')}
                  hint={t('rules.editor.cooldownHint')}
                  minutes={cooldown.minutes}
                  seconds={cooldown.seconds}
                  error={fieldError('cooldown_seconds')}
                  onChange={(m, s) => dispatch({ type: 'patch', patch: { cooldown_seconds: joinSeconds(m, s) } })}
                />
                <Field label={t('rules.editor.grace')} hint={t('rules.editor.graceHint')} error={fieldError('grace_seconds')}>
                  <div className="input-group">
                    <Input type="number" min={0} max={RULE_LIMITS.graceMax} value={spec.grace_seconds} onChange={(e) => dispatch({ type: 'patch', patch: { grace_seconds: Math.max(0, Math.floor(Number(e.target.value) || 0)) } })} />
                    <span className="input-group__addon">{t('common.secondsShort')}</span>
                  </div>
                </Field>
              </div>
            </Card>

            <Card title={t('rules.editor.sections.schedule')} id={sectionDomId('schedule')}>
              <div className="stack">
                <SegmentedControl<ScheduleMode>
                  label={t('rules.editor.sections.schedule')}
                  value={spec.schedule.mode}
                  onChange={(mode) => dispatch({ type: 'scheduleMode', mode })}
                  options={catalog.schedule_modes.map((m) => ({ value: m, label: t(`enums.scheduleMode.${m}`) }))}
                />
                <p className="text-sm muted">{t(`rules.editor.scheduleHint.${spec.schedule.mode}`)}</p>
                {spec.schedule.mode === 'custom' ? (
                  <div className="stack-sm">
                    {spec.schedule.windows.map((w, index) => {
                      const kind = windowKind(w);
                      const rowIssues = indexedIssues(shown, 'schedule', index);
                      return (
                        <div key={index} className="rule-window">
                          <div className="row-wrap" role="group" aria-label={t('rules.editor.windowDays', { index: index + 1 })}>
                            {[0, 1, 2, 3, 4, 5, 6].map((d) => (
                              <Checkbox key={d} label={weekdayName(d, lang, 'short')} checked={w.days.includes(d)} onChange={() => dispatch({ type: 'toggleWindowDay', index, day: d })} />
                            ))}
                          </div>
                          <div className="row-wrap" style={{ alignItems: 'flex-end' }}>
                            <Field label={t('common.start')}>
                              <Input type="time" value={w.start} onChange={(e) => dispatch({ type: 'updateWindow', index, patch: { start: e.target.value } })} />
                            </Field>
                            <Field label={t('common.end')}>
                              <Input type="time" value={w.end} onChange={(e) => dispatch({ type: 'updateWindow', index, patch: { end: e.target.value } })} />
                            </Field>
                            {kind !== 'same_day' ? <Badge tone={kind === 'invalid' ? 'critical' : 'info'}>{t(`rules.editor.windowKind.${kind}`)}</Badge> : null}
                            <IconButton icon="trash" label={t('rules.editor.removeWindow', { index: index + 1 })} onClick={() => dispatch({ type: 'removeWindow', index })} />
                          </div>
                          {rowIssues.map((i, k) => (
                            <div key={k} className="field__error">
                              {issueMessage(i, t, lang)}
                            </div>
                          ))}
                        </div>
                      );
                    })}
                    {fieldError('schedule') && spec.schedule.windows.length === 0 ? <div className="field__error">{fieldError('schedule')}</div> : null}
                    <div>
                      <Button size="sm" icon="plus" onClick={() => dispatch({ type: 'addWindow' })} disabled={spec.schedule.windows.length >= RULE_LIMITS.windowsMax}>
                        {t('rules.editor.addWindow')}
                      </Button>
                    </div>
                  </div>
                ) : null}
              </div>
            </Card>

            <Card title={t('rules.editor.sections.scope')} subtitle={t('rules.editor.scopeHint')} id={sectionDomId('scope')}>
              <div className="stack">
                {orgManage && !rule ? (
                  <SegmentedControl
                    label={t('rules.editor.scopeKind')}
                    value={scopeKind}
                    onChange={(kind) => dispatch({ type: 'scopeKind', kind })}
                    options={[
                      { value: 'store', label: t('rules.editor.scopeStore', { store: store?.name ?? '' }) },
                      { value: 'org', label: t('common.orgWide') },
                    ]}
                  />
                ) : (
                  <Badge tone="outline" icon="store">
                    {scopeKind === 'org' ? t('common.orgWide') : t('rules.editor.scopeStore', { store: store?.name ?? '' })}
                  </Badge>
                )}
                {metric?.requires_zone_scope ? <Banner tone="info">{t('rules.editor.zoneScopeRequired')}</Banner> : null}
                <div className="form-grid">
                  {scopeKind === 'org' ? (
                    <MultiSelect
                      label={t('rules.editor.scopeStores')}
                      placeholder={t('rules.editor.allStores')}
                      options={me.stores.map((s) => ({ value: s.id, label: s.name }))}
                      value={spec.scope.store_ids}
                      onChange={(v) => dispatch({ type: 'scope', patch: { store_ids: v } })}
                    />
                  ) : null}
                  {dims.cameras && scopeKind === 'store' ? (
                    <MultiSelect
                      label={t('common.cameras')}
                      placeholder={t('rules.editor.allCameras')}
                      options={(cameras.data ?? []).map((c) => ({ value: c.id, label: c.name }))}
                      value={spec.scope.camera_ids}
                      onChange={(v) => dispatch({ type: 'scope', patch: { camera_ids: v } })}
                    />
                  ) : null}
                  {dims.zones && scopeKind === 'store' ? (
                    <MultiSelect
                      label={t('common.zones')}
                      placeholder={t('rules.editor.allZones')}
                      options={(zones.data ?? []).map((z) => ({ value: z.id, label: `${z.name} · ${t(`enums.zoneType.${z.type}`)}`, searchText: z.name }))}
                      value={spec.scope.zone_ids}
                      onChange={(v) => dispatch({ type: 'scope', patch: { zone_ids: v } })}
                    />
                  ) : null}
                  {dims.zoneTypes ? (
                    <MultiSelect<ZoneType>
                      label={t('rules.editor.zoneTypes')}
                      placeholder={t('rules.editor.allZoneTypes')}
                      options={zoneTypeOptions.map((z) => ({ value: z, label: t(`enums.zoneType.${z}`) }))}
                      value={spec.scope.zone_types}
                      onChange={(v) => dispatch({ type: 'scope', patch: { zone_types: v } })}
                    />
                  ) : null}
                  {dims.roles ? (
                    <MultiSelect
                      label={t('rules.editor.roles')}
                      placeholder={t('rules.editor.allRoles')}
                      options={[...new Set([...roles, ...spec.scope.roles])].map((r) => ({ value: r, label: r }))}
                      value={spec.scope.roles}
                      onChange={(v) => dispatch({ type: 'scope', patch: { roles: v } })}
                    />
                  ) : null}
                </div>
                {fieldError('scope') ? <div className="field__error">{fieldError('scope')}</div> : null}
              </div>
            </Card>

            <Card title={t('rules.editor.sections.severity')} id={sectionDomId('severity')}>
              <div className="row-wrap">
                <SegmentedControl<Severity>
                  label={t('rules.editor.sections.severity')}
                  value={spec.severity}
                  onChange={(severity) => dispatch({ type: 'patch', patch: { severity } })}
                  options={SEVERITIES.map((s) => ({ value: s, label: t(`enums.severity.${s}`) }))}
                />
                <SeverityBadge severity={spec.severity} />
              </div>
            </Card>

            <Card title={t('rules.editor.sections.actions')} subtitle={t('rules.editor.actionsHint')} id={sectionDomId('actions')}>
              <div className="stack">
                {spec.actions.length === 0 ? <p className="text-sm muted">{t('rules.editor.noActions')}</p> : null}
                {spec.actions.map((a, index) => {
                  const targetErr = actionTargetError(a.channel, a.target);
                  return (
                    <div key={index} className="rule-action">
                      <Field label={t('rules.editor.channel')}>
                        <Select value={a.channel} onChange={(e) => dispatch({ type: 'updateAction', index, patch: { channel: e.target.value as typeof a.channel } })}>
                          {catalog.channels.map((c) => (
                            <option key={c} value={c}>
                              {t(`enums.channel.${c}`)}
                            </option>
                          ))}
                        </Select>
                      </Field>
                      {a.channel !== 'in_app' ? (
                        <Field label={t('rules.editor.target')} hint={targetHelp(a.channel, t)} error={targetErr ? targetErrorMessage(targetErr, t) : undefined}>
                          <Input value={a.target ?? ''} placeholder={targetPlaceholder(a.channel, t)} maxLength={RULE_LIMITS.targetMax} onChange={(e) => dispatch({ type: 'updateAction', index, patch: { target: e.target.value || null } })} />
                        </Field>
                      ) : (
                        <p className="text-sm muted" style={{ alignSelf: 'center' }}>
                          {t('rules.editor.inAppHint')}
                        </p>
                      )}
                      <div className="row-wrap" style={{ alignSelf: 'end' }}>
                        <Checkbox label={t('rules.editor.notifyOnResolve')} checked={a.notify_on_resolve} onChange={(e) => dispatch({ type: 'updateAction', index, patch: { notify_on_resolve: e.target.checked } })} />
                        <IconButton icon="trash" label={t('rules.editor.removeAction', { index: index + 1 })} onClick={() => dispatch({ type: 'removeAction', index })} />
                      </div>
                    </div>
                  );
                })}
                <div>
                  <Button size="sm" icon="plus" onClick={() => dispatch({ type: 'addAction', channels: catalog.channels })} disabled={spec.actions.length >= RULE_LIMITS.actionsMax}>
                    {t('rules.editor.addAction')}
                  </Button>
                </div>
              </div>
            </Card>
          </fieldset>
        </form>

        <aside className="stack rule-editor__aside">
          <Card title={t('rules.editor.summary')}>
            <div className="stack" aria-live="polite">
              <p className="rule-editor__description">{description || t('rules.editor.noDescription')}</p>
              {server.status === 'checking' ? (
                <span className="text-xs muted row gap-1">
                  <span className="spinner" aria-hidden="true" /> {t('rules.editor.checking')}
                </span>
              ) : server.status === 'done' ? (
                server.result.valid ? (
                  <Badge tone="success" icon="checkCircle">
                    {t('rules.editor.valid')}
                  </Badge>
                ) : (
                  <Banner tone="critical" title={t('rules.editor.serverInvalid')} role="alert">
                    <ul style={{ margin: 0, paddingLeft: 18 }}>
                      {server.result.errors.map((err, i) => (
                        <li key={i}>{err}</li>
                      ))}
                    </ul>
                  </Banner>
                )
              ) : server.status === 'error' ? (
                <span className="text-xs muted">{t('rules.editor.validateUnavailable')}</span>
              ) : null}
              {shown.length > 0 ? (
                <Banner tone="warning" title={t('rules.editor.fixIssues', { count: shown.length })}>
                  <ul style={{ margin: 0, paddingLeft: 18 }}>
                    {shown.map((i, k) => (
                      <li key={k}>{issueMessage(i, t, lang)}</li>
                    ))}
                  </ul>
                </Banner>
              ) : null}
              <InlineError error={create.error ?? update.error} />
              {canManage ? (
                <div className="row-wrap">
                  <Button variant="primary" icon="save" onClick={save} loading={saving} disabled={metricUnavailable || (rule !== null && !dirty)}>
                    {rule ? t('common.saveChanges') : t('rules.editor.create')}
                  </Button>
                  <Button onClick={() => navigate('/rules')}>{t('common.cancel')}</Button>
                  {rule ? (
                    <Button variant="ghost" icon="trash" onClick={() => setConfirmDelete(true)}>
                      {t('common.delete')}
                    </Button>
                  ) : null}
                </div>
              ) : null}
              {dirty && canManage ? <span className="text-xs muted">{t('common.unsavedChanges')}</span> : null}
            </div>
          </Card>
          {canManage && storeId && !rule ? (
            <NaturalLanguageBox
              storeId={storeId}
              initialText={nlDraft?.text ?? ''}
              applied={applied}
              onDraft={(draft) => {
                setApplied(draft);
                dispatch({ type: 'replace', spec: completeRuleSpec(draft.response.rule) });
                toast.info(t('rules.editor.draftLoaded'));
              }}
            />
          ) : null}
        </aside>
      </div>
      <ConfirmDialog
        open={confirmDelete}
        title={t('rules.editor.deleteTitle', { name: rule?.name ?? '' })}
        message={t('rules.editor.deleteBody')}
        confirmLabel={t('common.delete')}
        loading={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          rule &&
          remove.mutate(rule.id, {
            onSuccess: () => {
              toast.success(t('rules.editor.deleted', { name: rule.name }));
              navigate('/rules');
            },
          })
        }
        onCancel={() => setConfirmDelete(false)}
      />
    </>
  );
}

function DurationField({ label, hint, minutes, seconds, error, onChange }: { label: string; hint: string; minutes: number; seconds: number; error?: string; onChange: (m: number, s: number) => void }) {
  const { t } = useTranslation();
  return (
    <fieldset className="fieldset rule-duration">
      <legend>{label}</legend>
      <div className="row-wrap">
        <Field label={t('rules.editor.minutes')}>
          <Input type="number" min={0} value={minutes} onChange={(e) => onChange(Math.max(0, Math.floor(Number(e.target.value) || 0)), seconds)} />
        </Field>
        <Field label={t('rules.editor.seconds')}>
          <Input type="number" min={0} max={59} value={seconds} onChange={(e) => onChange(minutes, Math.max(0, Math.floor(Number(e.target.value) || 0)))} />
        </Field>
      </div>
      <div className="field__hint mt-1">{hint}</div>
      {error ? <div className="field__error mt-1">{error}</div> : null}
    </fieldset>
  );
}

function ThresholdInput({
  spec,
  metric,
  error,
  onChange,
  onBool,
}: {
  spec: RuleSpec;
  metric: ReturnType<typeof findMetric>;
  error?: string;
  onChange: (value: RuleSpec['threshold']) => void;
  onBool: (positive: boolean) => void;
}) {
  const { t } = useTranslation();
  if (!metric) return null;
  if (metric.value_type === 'bool') {
    return (
      <div className="field">
        <span className="field__label">{t('rules.editor.threshold')}</span>
        <SegmentedControl
          label={t('rules.editor.threshold')}
          value={isPositiveBool(spec) ? 'yes' : 'no'}
          onChange={(v) => onBool(v === 'yes')}
          options={[
            { value: 'yes', label: t('rules.editor.boolYes') },
            { value: 'no', label: t('rules.editor.boolNo') },
          ]}
        />
      </div>
    );
  }
  if (metric.value_type === 'number') {
    const unit = unitLabel(metric.unit, t);
    return (
      <Field label={t('rules.editor.threshold')} error={error} hint={metric.min_value !== null && metric.max_value !== null ? t('rules.editor.range', { min: metric.min_value, max: metric.max_value }) : undefined}>
        <div className="input-group">
          <Input type="number" inputMode="decimal" step="any" value={typeof spec.threshold === 'number' || typeof spec.threshold === 'string' ? String(spec.threshold) : ''} onChange={(e) => onChange(e.target.value)} />
          {unit ? <span className="input-group__addon">{unit}</span> : null}
        </div>
      </Field>
    );
  }
  const values = metric.enum_values.length ? metric.enum_values : [...ACTIVITY_THRESHOLD_VALUES];
  if (spec.operator === 'in') {
    return (
      <div className="field">
        <MultiSelect
          label={t('rules.editor.states')}
          options={values.map((v) => ({ value: v, label: t(`enums.activityState.${v}`) }))}
          value={Array.isArray(spec.threshold) ? spec.threshold : []}
          onChange={(v) => onChange(v)}
          placeholder={t('common.select')}
        />
        {error ? <div className="field__error">{error}</div> : null}
      </div>
    );
  }
  return (
    <Field label={t('rules.editor.state')} error={error}>
      <Select value={typeof spec.threshold === 'string' ? spec.threshold : ''} onChange={(e) => onChange(e.target.value)}>
        {values.map((v) => (
          <option key={v} value={v}>
            {t(`enums.activityState.${v}`)}
          </option>
        ))}
      </Select>
    </Field>
  );
}

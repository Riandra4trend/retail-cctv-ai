/**
 * Rules (CV-FR-80/81/86): the selected store's rules (store-specific + organization-wide), the
 * template gallery and natural-language rule creation.
 */
import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { qk } from '@/api/queryKeys';
import { useDeleteRule, useRuleCatalog, useRules, useUpdateRule } from '@/api/rules';
import type { Rule } from '@/api/types';
import { useStoreContext } from '@/app/StoreProvider';
import { useMe } from '@/auth/MeProvider';
import { Badge } from '@/components/status';
import { Button, buttonClass } from '@/components/ui/Button';
import { EmptyState, ErrorState, QueryState, SkeletonBlock, SkeletonTable } from '@/components/ui/Feedback';
import { Icon } from '@/components/ui/Icon';
import { PageHeader, Tabs, tabPanelProps } from '@/components/ui/Layout';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { errorMessage, errorTitle } from '@/lib/errors';
import { NaturalLanguageBox } from './NaturalLanguageBox';
import type { NlDraft } from './ruleEditorState';
import { canManageRule, patchRuleList } from './rulesListLogic';
import { RulesTable } from './RulesTable';
import { TemplateGallery } from './TemplateGallery';
import './rules.css';

type TabId = 'rules' | 'templates';
const TABS_ID = 'rules-tabs';

export default function RulesPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const toast = useToast();
  const qc = useQueryClient();
  const { storeId, store } = useStoreContext();
  const { can, me } = useMe();
  const [params, setParams] = useSearchParams();
  const tab: TabId = params.get('tab') === 'templates' ? 'templates' : 'rules';

  const orgManage = me.org_permissions.includes('rules.manage');
  const canManageStore = storeId !== null && can('rules.manage', storeId);
  const rulesQ = useRules(storeId, { enabled: storeId !== null });
  const catalogQ = useRuleCatalog();
  const updateRule = useUpdateRule();
  const deleteRule = useDeleteRule();

  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [toDelete, setToDelete] = useState<Rule | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const setTab = (next: TabId) =>
    setParams(
      (prev) => {
        const out = new URLSearchParams(prev);
        if (next === 'rules') out.delete('tab');
        else out.set('tab', next);
        return out;
      },
      { replace: true },
    );

  const canManage = useCallback((rule: Rule) => canManageRule(rule, can, orgManage), [can, orgManage]);

  const onToggle = async (rule: Rule, enabled: boolean) => {
    setPending((p) => ({ ...p, [rule.id]: enabled }));
    try {
      const updated = await updateRule.mutateAsync({ id: rule.id, body: { enabled } });
      qc.setQueryData<Rule[]>(qk.rules.list(storeId), (list) => patchRuleList(list, rule.id, updated));
      toast.success(enabled ? t('rules.toast.enabled') : t('rules.toast.disabled'), rule.name);
    } catch (err) {
      toast.error(errorTitle(err, t), errorMessage(err, t));
    } finally {
      if (mounted.current) {
        setPending((p) => {
          const next = { ...p };
          delete next[rule.id];
          return next;
        });
      }
    }
  };

  const confirmDelete = () => {
    const rule = toDelete;
    if (!rule) return;
    deleteRule.mutate(rule.id, {
      onSuccess: () => {
        qc.setQueryData<Rule[]>(qk.rules.list(storeId), (list) => patchRuleList(list, rule.id, null));
        toast.success(t('rules.toast.deleted'), rule.name);
        setToDelete(null);
      },
    });
  };

  const onDraft = (draft: NlDraft) => navigate('/rules/new', { state: { nlDraft: draft } });

  const header = (
    <PageHeader
      title={t('rules.page.title')}
      description={t('rules.page.description')}
      actions={
        canManageStore ? (
          <Link to="/rules/new" className={buttonClass('primary')}>
            <Icon name="plus" size={17} />
            {t('rules.page.newRule')}
          </Link>
        ) : null
      }
    />
  );

  if (storeId === null) {
    return (
      <>
        {header}
        <EmptyState icon="store" title={t('rules.page.noStore')} description={t('rules.page.noStoreHint')} />
      </>
    );
  }

  const rules = rulesQ.data;

  return (
    <div className="rules-page">
      {header}
      <div className="stack">
        {canManageStore ? <NaturalLanguageBox storeId={storeId} onDraft={onDraft} /> : null}

        <Tabs<TabId>
          label={t('rules.tabs.label')}
          idPrefix={TABS_ID}
          value={tab}
          onChange={setTab}
          tabs={[
            {
              id: 'rules',
              label: t('rules.tabs.rules'),
              icon: 'rules',
              badge: rules ? (
                <Badge size="sm" tone="neutral">
                  {rules.length}
                </Badge>
              ) : undefined,
            },
            {
              id: 'templates',
              label: t('rules.tabs.templates'),
              icon: 'layers',
              badge: catalogQ.data ? (
                <Badge size="sm" tone="neutral">
                  {catalogQ.data.templates.length}
                </Badge>
              ) : undefined,
            },
          ]}
        />

        <div {...tabPanelProps(TABS_ID, tab)} className="rules-page__panel">
          {tab === 'rules' ? (
            <QueryState
              query={rulesQ}
              loading={<SkeletonTable rows={5} columns={5} />}
              isEmpty={(list) => list.length === 0}
              empty={
                <EmptyState
                  icon="rules"
                  title={t('rules.list.emptyTitle', { store: store?.name ?? '' })}
                  description={t('rules.list.emptyDescription')}
                  action={
                    <div className="row-wrap">
                      <Button variant="primary" icon="layers" onClick={() => setTab('templates')}>
                        {t('rules.list.browseTemplates')}
                      </Button>
                      {canManageStore ? (
                        <Link to="/rules/new" className={buttonClass('secondary')}>
                          <Icon name="plus" size={17} />
                          {t('rules.page.newRule')}
                        </Link>
                      ) : null}
                    </div>
                  }
                />
              }
            >
              {(list) => (
                <RulesTable
                  rules={list}
                  catalog={catalogQ.data}
                  storeId={storeId}
                  canManage={canManage}
                  pending={pending}
                  onToggle={(rule, enabled) => void onToggle(rule, enabled)}
                  onDelete={(rule) => {
                    deleteRule.reset();
                    setToDelete(rule);
                  }}
                />
              )}
            </QueryState>
          ) : catalogQ.isLoading ? (
            <SkeletonBlock lines={6} />
          ) : catalogQ.data ? (
            <TemplateGallery catalog={catalogQ.data} rules={rules} canManage={canManageStore} />
          ) : (
            <ErrorState error={catalogQ.error} onRetry={() => void catalogQ.refetch()} />
          )}
        </div>
      </div>

      <ConfirmDialog
        open={toDelete !== null}
        title={t('rules.delete.title')}
        message={toDelete ? t('rules.delete.message', { name: toDelete.name }) : undefined}
        confirmLabel={t('rules.delete.confirm')}
        variant="danger"
        loading={deleteRule.isPending}
        error={deleteRule.error}
        onConfirm={confirmDelete}
        onCancel={() => {
          if (deleteRule.isPending) return;
          setToDelete(null);
          deleteRule.reset();
        }}
      />
    </div>
  );
}

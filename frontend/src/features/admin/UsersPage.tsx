/** Users (users.manage): search, invite with role + scope assignments, edit, deactivate. */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useCreateUser, usePutUserAssignments, useUpdateUser, useUsers } from '@/api/admin';
import type { Locale, UserWithAssignments } from '@/api/types';
import { RelativeTime } from '@/components/DateTime';
import { Badge } from '@/components/status';
import { Button, IconButton } from '@/components/ui/Button';
import { EmptyState, ErrorState, InlineError, SkeletonTable } from '@/components/ui/Feedback';
import { Field, Input, SearchInput, Select } from '@/components/ui/Form';
import { Card, PageHeader } from '@/components/ui/Layout';
import { ConfirmDialog, Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import { useDebouncedValue } from '@/lib/hooks';
import { AssignmentBadges } from './components/AssignmentBadges';
import { AssignmentsEditor } from './components/AssignmentsEditor';
import { assignmentsValid, fromRoleAssignments, newAssignmentDraft, sameAssignments, toAssignmentInputs, type AssignmentDraft } from './utils/assignments';
import './admin.css';

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export default function UsersPage() {
  const { t } = useTranslation();
  const toast = useToast();
  const [q, setQ] = useState('');
  const debounced = useDebouncedValue(q, 300);
  const users = useUsers(debounced);
  const update = useUpdateUser();
  const [editing, setEditing] = useState<UserWithAssignments | 'new' | null>(null);
  const [toggling, setToggling] = useState<UserWithAssignments | null>(null);
  const list = users.data ?? [];

  return (
    <>
      <PageHeader
        title={t('nav.users')}
        description={t('admin.users.description')}
        actions={
          <Button variant="primary" icon="plus" onClick={() => setEditing('new')}>
            {t('admin.users.invite')}
          </Button>
        }
      />
      <Card flush>
        <div className="toolbar" style={{ padding: '16px 20px 0' }}>
          <SearchInput label={t('admin.users.search')} value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 260 }} />
          {users.isFetching && users.data ? <span className="text-xs muted">{t('common.loading')}</span> : null}
        </div>
        {users.isLoading ? (
          <SkeletonTable rows={5} columns={5} />
        ) : !users.data ? (
          <ErrorState error={users.error} onRetry={() => void users.refetch()} />
        ) : list.length === 0 ? (
          <EmptyState icon="users" title={debounced ? t('admin.users.noMatch') : t('admin.users.empty')} />
        ) : (
          <div className="table-wrap mt-3">
            <table className="table admin-table">
              <thead>
                <tr>
                  <th>{t('common.name')}</th>
                  <th>{t('admin.users.roles')}</th>
                  <th>{t('common.status')}</th>
                  <th>{t('admin.users.lastLogin')}</th>
                  <th className="sr-only">{t('common.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {list.map((u) => (
                  <tr key={u.id}>
                    <td>
                      <div className="strong">{u.name || u.email}</div>
                      <div className="text-xs muted">{u.email}</div>
                    </td>
                    <td className="admin-cell-wrap">
                      <AssignmentBadges assignments={u.assignments} />
                    </td>
                    <td>{u.is_active ? <Badge tone="success" icon="checkCircle">{t('admin.users.active')}</Badge> : <Badge tone="outline" icon="minus">{t('admin.users.inactive')}</Badge>}</td>
                    <td className="nowrap text-sm">{u.last_login_at ? <RelativeTime value={u.last_login_at} /> : t('common.never')}</td>
                    <td className="admin-cell-actions">
                      <IconButton size="sm" icon="edit" label={t('admin.users.editNamed', { name: u.name || u.email })} onClick={() => setEditing(u)} />
                      <Button size="sm" variant="ghost" onClick={() => setToggling(u)}>
                        {u.is_active ? t('admin.users.deactivate') : t('admin.users.reactivate')}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {editing ? <UserModal user={editing === 'new' ? null : editing} onClose={() => setEditing(null)} /> : null}
      <ConfirmDialog
        open={toggling !== null}
        variant={toggling?.is_active ? 'danger' : 'primary'}
        title={toggling?.is_active ? t('admin.users.deactivateTitle', { name: toggling.name || toggling.email }) : t('admin.users.reactivateTitle', { name: toggling?.name || toggling?.email || '' })}
        message={toggling?.is_active ? t('admin.users.deactivateBody') : t('admin.users.reactivateBody')}
        confirmLabel={toggling?.is_active ? t('admin.users.deactivate') : t('admin.users.reactivate')}
        loading={update.isPending}
        error={update.error}
        onConfirm={() =>
          toggling &&
          update.mutate(
            { id: toggling.id, body: { is_active: !toggling.is_active } },
            {
              onSuccess: () => {
                toast.success(toggling.is_active ? t('admin.users.deactivated') : t('admin.users.reactivated'));
                setToggling(null);
              },
            },
          )
        }
        onCancel={() => setToggling(null)}
      />
    </>
  );
}

function UserModal({ user, onClose }: { user: UserWithAssignments | null; onClose: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const create = useCreateUser();
  const update = useUpdateUser();
  const putAssignments = usePutUserAssignments();
  const [email, setEmail] = useState(user?.email ?? '');
  const [name, setName] = useState(user?.name ?? '');
  const [locale, setLocale] = useState<Locale>(user?.locale ?? 'id');
  const [rows, setRows] = useState<AssignmentDraft[]>(() => (user ? fromRoleAssignments(user.assignments) : [newAssignmentDraft()]));
  const [submitted, setSubmitted] = useState(false);
  const pending = create.isPending || update.isPending || putAssignments.isPending;
  const error = create.error ?? update.error ?? putAssignments.error;
  const emailInvalid = !user && !EMAIL_RE.test(email.trim());
  const nameInvalid = !name.trim();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (emailInvalid || nameInvalid || !assignmentsValid(rows)) return;
    const assignments = toAssignmentInputs(rows);
    try {
      if (!user) {
        await create.mutateAsync({ email: email.trim(), name: name.trim(), locale, assignments });
        toast.success(t('admin.users.invited', { email: email.trim() }));
      } else {
        if (name.trim() !== user.name || locale !== user.locale) await update.mutateAsync({ id: user.id, body: { name: name.trim(), locale } });
        const current = toAssignmentInputs(fromRoleAssignments(user.assignments));
        if (!sameAssignments(current, assignments)) await putAssignments.mutateAsync({ id: user.id, assignments });
        toast.success(t('admin.users.updated', { name: name.trim() }));
      }
      onClose();
    } catch {
      /* the error is shown in the dialog */
    }
  };

  return (
    <Modal
      open
      size="lg"
      onClose={onClose}
      title={user ? t('admin.users.editTitle') : t('admin.users.inviteTitle')}
      description={user ? user.email : t('admin.users.inviteDescription')}
      footer={
        <>
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <Button type="submit" form="user-form" variant="primary" loading={pending}>
            {user ? t('common.saveChanges') : t('admin.users.sendInvite')}
          </Button>
        </>
      }
    >
      <form id="user-form" className="stack" onSubmit={(e) => void submit(e)} noValidate>
        <div className="form-grid">
          {!user ? (
            <Field label={t('profile.email')} required error={submitted && emailInvalid ? t('admin.users.emailInvalid') : undefined}>
              <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="off" />
            </Field>
          ) : null}
          <Field label={t('common.name')} required error={submitted && nameInvalid ? t('admin.users.nameRequired') : undefined}>
            <Input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label={t('profile.language')}>
            <Select value={locale} onChange={(e) => setLocale(e.target.value as Locale)}>
              <option value="id">{t('shell.languageId')}</option>
              <option value="en">{t('shell.languageEn')}</option>
            </Select>
          </Field>
        </div>
        <AssignmentsEditor rows={rows} onChange={setRows} showIssues={submitted} disabled={pending} />
        <InlineError error={error} />
      </form>
    </Modal>
  );
}

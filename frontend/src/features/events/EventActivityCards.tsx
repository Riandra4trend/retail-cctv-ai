/** Status history, comment thread and person-label correction for the event detail page. */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useAddEventComment, useLabelTrack } from '@/api/events';
import type { EventDetail, TrackLabelResponse } from '@/api/types';
import { useMe } from '@/auth/MeProvider';
import { DateTime, RelativeTime } from '@/components/DateTime';
import { Badge, EventStatusBadge } from '@/components/status';
import { Button } from '@/components/ui/Button';
import { Banner, InlineError } from '@/components/ui/Feedback';
import { Field, Textarea } from '@/components/ui/Form';
import { Icon } from '@/components/ui/Icon';
import { Card } from '@/components/ui/Layout';
import { COMMENT_MAX, commentError, initials } from './eventFormat';

export function EventHistoryCard({ event }: { event: EventDetail }) {
  const { t } = useTranslation();
  const items = [...event.history].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  return (
    <Card title={t('events.history.title')}>
      {items.length === 0 ? (
        <p className="text-sm muted">{t('events.history.empty')}</p>
      ) : (
        <ol className="timeline">
          {items.map((h, i) => (
            <li key={`${h.at}-${i}`} className="timeline__item">
              <span className="timeline__dot" aria-hidden="true" />
              <div className="row-wrap gap-1">
                {h.from_status ? (
                  <>
                    <EventStatusBadge status={h.from_status} size="sm" />
                    <Icon name="arrowRight" size={14} label={t('events.history.changedTo')} />
                  </>
                ) : (
                  <span className="text-sm">{t('events.history.created')}</span>
                )}
                <EventStatusBadge status={h.to_status} size="sm" />
              </div>
              <div className="text-xs muted mt-1">
                {h.user_name ?? t('events.history.system')}
                {' · '}
                <DateTime value={h.at} storeId={event.store_id} format="datetime-seconds" />
              </div>
              {h.note ? <p className="events-note text-sm">{h.note}</p> : null}
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

export function EventCommentsCard({ event }: { event: EventDetail }) {
  const { t } = useTranslation();
  const { can } = useMe();
  const canComment = can('events.manage', event.store_id);
  const addComment = useAddEventComment();
  const [body, setBody] = useState('');
  const [touched, setTouched] = useState(false);
  const issue = commentError(body, true);
  const comments = [...event.comments].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (issue) return;
    addComment.mutate(
      { id: event.id, body: body.trim() },
      {
        onSuccess: () => {
          setBody('');
          setTouched(false);
        },
      },
    );
  };

  return (
    <Card
      title={t('events.comments.title')}
      actions={comments.length > 0 ? <Badge size="sm">{comments.length}</Badge> : undefined}
    >
      <div className="stack">
        {comments.length === 0 ? (
          <p className="text-sm muted">{t('events.comments.empty')}</p>
        ) : (
          <ul className="events-comments" role="list">
            {comments.map((c) => (
              <li key={c.id} className="events-comment">
                <span className="avatar" aria-hidden="true">
                  {initials(c.user_name)}
                </span>
                <div className="grow">
                  <div className="row-wrap gap-1">
                    <span className="strong text-sm">{c.user_name}</span>
                    <span className="text-xs muted">
                      <RelativeTime value={c.created_at} storeId={event.store_id} />
                    </span>
                  </div>
                  <p className="events-comment__body text-sm">{c.body}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
        {canComment ? (
          <form className="stack-sm" onSubmit={submit} noValidate>
            <Field
              label={t('events.comments.add')}
              hint={t('events.comments.counter', { length: body.length, max: COMMENT_MAX })}
              error={touched && issue ? t(`events.workflow.commentErrors.${issue}`) : undefined}
            >
              <Textarea value={body} rows={3} maxLength={COMMENT_MAX} onChange={(e) => setBody(e.target.value)} />
            </Field>
            <InlineError error={addComment.error} />
            <div className="form-actions">
              <Button type="submit" variant="primary" icon="send" loading={addComment.isPending} disabled={body.trim().length === 0}>
                {t('events.comments.submit')}
              </Button>
            </div>
          </form>
        ) : null}
      </div>
    </Card>
  );
}

type LabelRole = 'employee' | 'customer';

/** Correct the employee/customer label of the track behind an event (`POST /tracks/label`). */
export function LabelCorrectionCard({ event, cameraId, trackId }: { event: EventDetail; cameraId: string; trackId: string }) {
  const { t } = useTranslation();
  const labelTrack = useLabelTrack();
  const [result, setResult] = useState<{ role: LabelRole; response: TrackLabelResponse } | null>(null);
  const currentRole = event.subject_role;

  const apply = (role: LabelRole) => {
    setResult(null);
    labelTrack.mutate(
      { store_id: event.store_id, camera_id: cameraId, track_id: trackId, role, event_id: event.id },
      { onSuccess: (response) => setResult({ role, response }) },
    );
  };

  const pendingRole = labelTrack.isPending ? labelTrack.variables?.role : undefined;

  return (
    <Card title={t('events.label.title')} subtitle={t('events.label.subtitle')}>
      <div className="stack-sm">
        <p className="text-sm">
          {t('events.label.current', { role: currentRole ? t(`enums.personRole.${currentRole}`) : t('enums.personRole.unknown') })}
        </p>
        <div className="row-wrap">
          <Button
            icon="user"
            onClick={() => apply('employee')}
            loading={pendingRole === 'employee'}
            disabled={labelTrack.isPending || currentRole === 'employee'}
          >
            {t('events.label.markEmployee')}
          </Button>
          <Button
            icon="customer"
            onClick={() => apply('customer')}
            loading={pendingRole === 'customer'}
            disabled={labelTrack.isPending || currentRole === 'customer'}
          >
            {t('events.label.markCustomer')}
          </Button>
        </div>
        {result ? (
          <Banner
            tone={result.response.applied_on_edge ? 'success' : 'info'}
            role="status"
            title={t('events.label.savedAs', { role: t(`enums.personRole.${result.role}`) })}
          >
            {result.response.applied_on_edge ? t('events.label.appliedOnEdge') : t('events.label.notAppliedOnEdge')}
          </Banner>
        ) : null}
        <InlineError error={labelTrack.error} />
      </div>
    </Card>
  );
}

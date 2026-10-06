/**
 * Review workflow (CV-FR-84/85): buttons for the transitions allowed from the current status and
 * a dialog collecting the optional comment (and the required reason for false positives).
 */
import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '@/api/client';
import { useTransitionEvent } from '@/api/events';
import type { Event, EventTransitionRequest } from '@/api/types';
import { Button, type ButtonVariant } from '@/components/ui/Button';
import { InlineError } from '@/components/ui/Feedback';
import { Field, Select, Textarea } from '@/components/ui/Form';
import { Modal } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';
import {
  COMMENT_MAX,
  commentError,
  FALSE_POSITIVE_REASONS,
  isFalsePositiveReason,
  workflowSteps,
  type FalsePositiveReason,
  type WorkflowAction,
  type WorkflowStep,
} from './eventFormat';

const ACTION_ICON: Record<WorkflowAction, string> = {
  acknowledge: 'eye',
  resolve: 'checkCircle',
  false_positive: 'xCircle',
  reopen: 'undo',
};

interface TransitionDialogProps {
  step: WorkflowStep | null;
  loading: boolean;
  error: unknown;
  onCancel: () => void;
  onSubmit: (body: EventTransitionRequest) => void;
}

export function TransitionDialog({ step, loading, error, onCancel, onSubmit }: TransitionDialogProps) {
  const { t } = useTranslation();
  const formId = useId();
  const [reason, setReason] = useState<FalsePositiveReason | ''>('');
  const [comment, setComment] = useState('');
  const [touched, setTouched] = useState(false);

  useEffect(() => {
    if (!step) return;
    setReason('');
    setComment('');
    setTouched(false);
  }, [step]);

  const action = step?.action ?? 'acknowledge';
  const isFalsePositive = step?.to === 'false_positive';
  const commentRequired = isFalsePositive && reason === 'other';
  const commentIssue = commentError(comment, commentRequired);
  const reasonMissing = isFalsePositive && reason === '';

  const submit = () => {
    setTouched(true);
    if (!step || reasonMissing || commentIssue) return;
    const body: EventTransitionRequest = { to: step.to };
    const trimmed = comment.trim();
    if (trimmed) body.comment = trimmed;
    if (isFalsePositive && reason) body.false_positive_reason = reason;
    onSubmit(body);
  };

  return (
    <Modal
      open={step !== null}
      onClose={() => {
        if (!loading) onCancel();
      }}
      title={t(`events.workflow.titles.${action}`)}
      description={t(`events.workflow.descriptions.${action}`)}
      size="sm"
      footer={
        <>
          <Button onClick={onCancel} disabled={loading}>
            {t('common.cancel')}
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            icon={ACTION_ICON[action]}
            loading={loading}
            data-autofocus={isFalsePositive ? undefined : true}
          >
            {t(`events.workflow.confirm.${action}`)}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        className="stack"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        {isFalsePositive ? (
          <Field label={t('events.workflow.reason')} required error={touched && reasonMissing ? t('events.workflow.reasonRequired') : undefined}>
            <Select value={reason} data-autofocus onChange={(e) => setReason(isFalsePositiveReason(e.target.value) ? e.target.value : '')}>
              <option value="">{t('common.select')}</option>
              {FALSE_POSITIVE_REASONS.map((r) => (
                <option key={r} value={r}>
                  {t(`events.fpReasons.${r}`)}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
        <Field
          label={commentRequired ? t('events.workflow.commentRequired') : t('events.workflow.comment')}
          required={commentRequired}
          hint={t('events.workflow.counter', { length: comment.length, max: COMMENT_MAX })}
          error={touched && commentIssue ? t(`events.workflow.commentErrors.${commentIssue}`) : undefined}
        >
          <Textarea value={comment} rows={3} maxLength={COMMENT_MAX} onChange={(e) => setComment(e.target.value)} />
        </Field>
        <InlineError error={error} />
      </form>
    </Modal>
  );
}

/**
 * Workflow buttons for users with `events.manage`. A 409 `invalid_transition` (someone else
 * changed the event) closes the dialog, reports the conflict to the page and refetches.
 */
export function WorkflowActions({
  event,
  onConflict,
  onRefetch,
}: {
  event: Event;
  onConflict: (error: unknown) => void;
  onRefetch: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const transition = useTransitionEvent();
  const [step, setStep] = useState<WorkflowStep | null>(null);
  const steps = workflowSteps(event.status);

  const variantFor = (s: WorkflowStep, index: number): ButtonVariant => (index === 0 && s.action !== 'reopen' ? 'primary' : 'secondary');

  const submit = (body: EventTransitionRequest) => {
    transition.mutate(
      { id: event.id, body },
      {
        onSuccess: (updated) => {
          setStep(null);
          onConflict(null);
          toast.success(t('events.workflow.success', { status: t(`enums.eventStatus.${updated.status}`) }));
        },
        onError: (error) => {
          if (isApiError(error) && (error.status === 409 || error.code === 'invalid_transition')) {
            setStep(null);
            onConflict(error);
            onRefetch();
          }
        },
      },
    );
  };

  return (
    <>
      {steps.map((s, i) => (
        <Button
          key={s.to}
          variant={variantFor(s, i)}
          icon={ACTION_ICON[s.action]}
          onClick={() => {
            transition.reset();
            onConflict(null);
            setStep(s);
          }}
        >
          {t(`events.workflow.actions.${s.action}`)}
        </Button>
      ))}
      <TransitionDialog
        step={step}
        loading={transition.isPending}
        error={transition.error}
        onCancel={() => setStep(null)}
        onSubmit={submit}
      />
    </>
  );
}

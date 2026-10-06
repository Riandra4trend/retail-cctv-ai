/** Confirmation for deleting a camera: soft delete, its zones are deactivated. */
import { useTranslation } from 'react-i18next';
import { useDeleteCamera } from '@/api/cameras';
import type { Camera } from '@/api/types';
import { ConfirmDialog } from '@/components/ui/Modal';
import { useToast } from '@/components/ui/Toast';

export function DeleteCameraDialog({ camera, onClose, onDeleted }: { camera: Camera | null; onClose: () => void; onDeleted?: () => void }) {
  const { t } = useTranslation();
  const toast = useToast();
  const remove = useDeleteCamera();
  const close = () => {
    remove.reset();
    onClose();
  };
  return (
    <ConfirmDialog
      open={camera !== null}
      title={t('cameras.delete.title', { name: camera?.name ?? '' })}
      message={
        <div className="stack-sm">
          <p>{t('cameras.delete.message')}</p>
          <p>{t('cameras.delete.zones')}</p>
        </div>
      }
      confirmLabel={t('cameras.delete.confirm')}
      loading={remove.isPending}
      error={remove.error}
      onCancel={close}
      onConfirm={() => {
        if (!camera) return;
        remove.mutate(
          { id: camera.id, storeId: camera.store_id },
          {
            onSuccess: () => {
              toast.success(t('cameras.delete.success', { name: camera.name }));
              remove.reset();
              onClose();
              onDeleted?.();
            },
          },
        );
      }}
    />
  );
}

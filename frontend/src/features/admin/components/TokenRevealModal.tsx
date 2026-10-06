/** Shows a freshly issued edge device token exactly once (create / rotate). */
import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { EdgeDeviceWithToken } from '@/api/types';
import { CopyButton } from '@/components/misc';
import { Button } from '@/components/ui/Button';
import { Banner } from '@/components/ui/Feedback';
import { DescriptionList } from '@/components/ui/Layout';
import { Modal } from '@/components/ui/Modal';

export interface TokenRevealModalProps {
  device: EdgeDeviceWithToken | null;
  kind: 'created' | 'rotated';
  onClose: () => void;
}

export function TokenRevealModal({ device, kind, onClose }: TokenRevealModalProps) {
  const { t } = useTranslation();
  const inputId = useId();
  if (!device) return null;
  return (
    <Modal
      open
      onClose={onClose}
      dismissible={false}
      title={kind === 'created' ? t('admin.stores.tokenCreatedTitle') : t('admin.stores.tokenRotatedTitle')}
      footer={
        <Button variant="primary" icon="check" onClick={onClose}>
          {t('admin.stores.tokenDone')}
        </Button>
      }
    >
      <div className="stack">
        <Banner tone="warning" title={t('admin.stores.tokenOnceTitle')} role="alert">
          {t('admin.stores.tokenOnceBody')}
        </Banner>
        <DescriptionList
          items={[
            { label: t('admin.stores.deviceName'), value: device.name },
            { label: t('admin.stores.deviceId'), value: <span className="mono">{device.device_id}</span> },
          ]}
        />
        <div className="field">
          <label htmlFor={inputId} className="field__label">
            {t('admin.stores.token')}
          </label>
          <div className="copy-field admin-token">
            <input
              id={inputId}
              className="input"
              value={device.token}
              readOnly
              spellCheck={false}
              autoComplete="off"
              onFocus={(e) => e.currentTarget.select()}
            />
            <CopyButton text={device.token} size="md" />
          </div>
        </div>
        <p className="text-sm" style={{ margin: 0 }}>
          {t('admin.stores.tokenInstructions')}
        </p>
      </div>
    </Modal>
  );
}

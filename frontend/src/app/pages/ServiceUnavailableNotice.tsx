import type { FC, ReactElement, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { errorMessage } from "@/lib/errors";
import { useOnlineStatus, useRetryWhenOnline } from "@/lib/useOnlineStatus";

type TServiceUnavailableNoticeProps = {
	error: unknown;
	onRetry: () => void;
	action?: ReactNode;
};

const COPY_KEY = {
	OFFLINE_TITLE: "errors.offlineTitle",
	OFFLINE_DETAIL: "errors.offlineDetail",
	UNAVAILABLE_TITLE: "errors.unavailableTitle",
	RETRY: "common.retry",
} as const;

const NOTICE_ICON = {
	OFFLINE: "wifiOff",
	UNAVAILABLE: "server",
	RETRY: "refresh",
} as const;

const ICON_SIZE = 20;
const BUTTON_SIZE = "sm";
const ALERT_ROLE = "alert";

export const ServiceUnavailableNotice: FC<TServiceUnavailableNoticeProps> = (
	props,
): ReactElement => {
	const { t } = useTranslation();
	const online = useOnlineStatus();
	useRetryWhenOnline(props.onRetry);

	return (
		<div className="state state--error" role={ALERT_ROLE}>
			<div className="state__icon">
				<Icon
					name={online ? NOTICE_ICON.UNAVAILABLE : NOTICE_ICON.OFFLINE}
					size={ICON_SIZE}
				/>
			</div>
			<div className="state__title">
				{online ? t(COPY_KEY.UNAVAILABLE_TITLE) : t(COPY_KEY.OFFLINE_TITLE)}
			</div>
			<div className="state__body">
				{online ? errorMessage(props.error, t) : t(COPY_KEY.OFFLINE_DETAIL)}
			</div>
			<div className="state__actions">
				<Button
					size={BUTTON_SIZE}
					icon={NOTICE_ICON.RETRY}
					onClick={props.onRetry}
				>
					{t(COPY_KEY.RETRY)}
				</Button>
				{props.action}
			</div>
		</div>
	);
};

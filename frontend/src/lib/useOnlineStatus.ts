import { useEffect, useRef, useSyncExternalStore } from "react";

const BROWSER_EVENT = {
	ONLINE: "online",
	OFFLINE: "offline",
} as const;

const subscribe = (onChange: () => void): (() => void) => {
	window.addEventListener(BROWSER_EVENT.ONLINE, onChange);
	window.addEventListener(BROWSER_EVENT.OFFLINE, onChange);
	return (): void => {
		window.removeEventListener(BROWSER_EVENT.ONLINE, onChange);
		window.removeEventListener(BROWSER_EVENT.OFFLINE, onChange);
	};
};

const onlineSnapshot = (): boolean => navigator.onLine;

const serverSnapshot = (): boolean => true;

export const useOnlineStatus = (): boolean =>
	useSyncExternalStore(subscribe, onlineSnapshot, serverSnapshot);

export const useRetryWhenOnline = (onRetry: () => void): void => {
	const retryRef = useRef(onRetry);

	useEffect((): void => {
		retryRef.current = onRetry;
	}, [onRetry]);

	useEffect((): (() => void) => {
		const handleOnline = (): void => retryRef.current();
		window.addEventListener(BROWSER_EVENT.ONLINE, handleOnline);
		return (): void =>
			window.removeEventListener(BROWSER_EVENT.ONLINE, handleOnline);
	}, []);
};

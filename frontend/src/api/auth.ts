import { useMutation, useQueryClient } from '@tanstack/react-query';
import { http } from './client';
import { qk } from './queryKeys';
import type { AuthConfig, DevLoginResponse, Me, MeUpdate } from './types';

export const getAuthConfig = (signal?: AbortSignal) =>
  http.get<AuthConfig>('/auth/config', undefined, { auth: false, signal });

export const devLogin = (email: string) =>
  http.post<DevLoginResponse>('/auth/dev-login', { email }, { auth: false });

export const getMe = (signal?: AbortSignal) => http.get<Me>('/me', undefined, { signal });

export const updateMe = (body: MeUpdate) => http.patch<Me>('/me', body);

export function useUpdateMe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: updateMe,
    onSuccess: (me) => qc.setQueryData(qk.me, me),
  });
}

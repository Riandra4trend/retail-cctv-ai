/**
 * Create / update / delete zones with optimistic updates of the camera's cached zone list:
 * `onMutate` patches `qk.zones.list({ camera_id })`, `onError` rolls the patch back and
 * `onSettled` refetches every zone list. Editor state is updated through `dispatch`.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, type Dispatch } from 'react';
import { useTranslation } from 'react-i18next';
import { qk } from '@/api/queryKeys';
import type { UUID, Zone, ZoneCreate, ZoneUpdate } from '@/api/types';
import { createZone, deleteZone, updateZone } from '@/api/zones';
import { useToast } from '@/components/ui/Toast';
import { errorMessage } from '@/lib/errors';
import type { EditorAction } from './editorState';
import { applyZoneUpdate, removeZone, replaceZone, restoreZone, upsertZone, zoneFromCreate } from './zoneCache';

/** Prefix shared by every zone list query (camera and store lists). */
const ZONE_LISTS = ['zones', 'list'] as const;

export interface CreateZoneVars {
  /** Local id of the draft; also used as the optimistic zone's id. */
  id: string;
  body: ZoneCreate;
}

export interface UpdateZoneVars {
  id: UUID;
  body: ZoneUpdate;
  createsVersion: boolean;
}

export interface DeleteZoneVars {
  id: UUID;
  name: string;
}

export function useZoneMutations({ cameraId, storeId, dispatch }: { cameraId: UUID; storeId: UUID; dispatch: Dispatch<EditorAction> }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { t } = useTranslation();
  const listKey = useMemo(() => qk.zones.list({ camera_id: cameraId }), [cameraId]);

  // Mutations may settle after the editor unmounted (camera switch); only the cache is touched then.
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const send = (action: EditorAction) => {
    if (mounted.current) dispatch(action);
  };
  const now = () => new Date().toISOString();

  const create = useMutation({
    mutationFn: ({ body }: CreateZoneVars) => createZone(body),
    onMutate: async ({ id, body }: CreateZoneVars) => {
      await qc.cancelQueries({ queryKey: listKey });
      qc.setQueryData<Zone[]>(listKey, (list) => upsertZone(list, zoneFromCreate(body, id, storeId, now())));
    },
    onSuccess: (zone: Zone, { id }: CreateZoneVars) => {
      qc.setQueryData<Zone[]>(listKey, (list) => replaceZone(list, id, zone));
      qc.setQueryData(qk.zones.detail(zone.id), zone);
      send({ type: 'createSucceeded', id, zoneId: zone.id });
      toast.success(t('zones.toast.created', { name: zone.name }));
    },
    onError: (error: unknown, { id }: CreateZoneVars) => {
      qc.setQueryData<Zone[]>(listKey, (list) => removeZone(list, id));
      send({ type: 'saveFailed', id, error });
      toast.error(t('zones.toast.saveFailed'), errorMessage(error, t));
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ZONE_LISTS }),
  });

  const update = useMutation({
    mutationFn: ({ id, body }: UpdateZoneVars) => updateZone(id, body),
    onMutate: async ({ id, body }: UpdateZoneVars) => {
      await qc.cancelQueries({ queryKey: listKey });
      const previous = qc.getQueryData<Zone[]>(listKey)?.find((z) => z.id === id);
      if (previous) qc.setQueryData<Zone[]>(listKey, (list) => upsertZone(list, applyZoneUpdate(previous, body, now())));
      return { previous };
    },
    onSuccess: (zone: Zone, { id, createsVersion }: UpdateZoneVars) => {
      qc.setQueryData<Zone[]>(listKey, (list) => upsertZone(list, zone));
      qc.setQueryData(qk.zones.detail(zone.id), zone);
      void qc.invalidateQueries({ queryKey: qk.zones.versions(zone.id) });
      send({ type: 'updateSucceeded', id });
      toast.success(
        createsVersion
          ? t('zones.toast.updatedVersion', { name: zone.name, version: zone.version })
          : t('zones.toast.updated', { name: zone.name }),
      );
    },
    onError: (error: unknown, { id }: UpdateZoneVars, context: { previous: Zone | undefined } | undefined) => {
      const previous = context?.previous;
      if (previous) qc.setQueryData<Zone[]>(listKey, (list) => upsertZone(list, previous));
      send({ type: 'saveFailed', id, error });
      toast.error(t('zones.toast.saveFailed'), errorMessage(error, t));
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ZONE_LISTS }),
  });

  const remove = useMutation({
    mutationFn: ({ id }: DeleteZoneVars) => deleteZone(id),
    onMutate: async ({ id }: DeleteZoneVars) => {
      send({ type: 'deleteRequested', id });
      await qc.cancelQueries({ queryKey: listKey });
      const list = qc.getQueryData<Zone[]>(listKey) ?? [];
      const index = list.findIndex((z) => z.id === id);
      qc.setQueryData<Zone[]>(listKey, (current) => removeZone(current, id));
      return { previous: index >= 0 ? list[index] : undefined, index };
    },
    onSuccess: (_data: void, { id, name }: DeleteZoneVars) => {
      qc.removeQueries({ queryKey: qk.zones.detail(id) });
      toast.success(t('zones.toast.deleted', { name }));
    },
    onError: (error: unknown, _vars: DeleteZoneVars, context: { previous: Zone | undefined; index: number } | undefined) => {
      const previous = context?.previous;
      if (previous) qc.setQueryData<Zone[]>(listKey, (list) => restoreZone(list, previous, context.index));
      toast.error(t('zones.toast.deleteFailed'), errorMessage(error, t));
    },
    onSettled: (_data: void | undefined, _error: unknown, { id }: DeleteZoneVars) => {
      send({ type: 'deleteSettled', id });
      return qc.invalidateQueries({ queryKey: ZONE_LISTS });
    },
  });

  return { create, update, remove };
}

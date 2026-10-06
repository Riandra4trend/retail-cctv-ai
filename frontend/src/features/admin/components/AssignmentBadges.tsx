/** One badge per role assignment: "Store manager · Kemang (Store)". */
import { useTranslation } from 'react-i18next';
import type { RoleAssignment, ScopeType } from '@/api/types';
import { Badge } from '@/components/status';

const SCOPE_ICON: Record<ScopeType, string> = { org: 'building', region: 'mapPin', store: 'store' };

export function AssignmentBadges({ assignments }: { assignments: readonly RoleAssignment[] }) {
  const { t } = useTranslation();
  if (assignments.length === 0) return <span className="text-sm muted">{t('admin.users.noRoles')}</span>;
  return (
    <span className="row-wrap gap-1">
      {assignments.map((a) => (
        <Badge key={a.id} tone={a.role === 'owner' ? 'accent' : 'outline'} icon={SCOPE_ICON[a.scope_type] ?? 'user'}>
          {t(`enums.role.${a.role}`)} · {a.scope_name}
          <span className="faint">({t(`enums.scopeType.${a.scope_type}`)})</span>
        </Badge>
      ))}
    </span>
  );
}

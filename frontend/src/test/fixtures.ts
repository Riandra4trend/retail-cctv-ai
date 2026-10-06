/**
 * Test fixtures reproducing `MetricSpec.to_dict()` / `RuleTemplate.to_dict()` output from
 * `contracts/cctv_contracts/rules.py`.
 */
import type { MetricSpecDict, RuleSpec, RuleTemplateDict } from '@/contracts';
import type { RuleCatalog } from '@/api/types';

const BOOL_OPS: MetricSpecDict['operators'] = ['==', '!='];
const NUM_OPS: MetricSpecDict['operators'] = ['>', '>=', '<', '<=', '==', '!='];
const PEOPLE: MetricSpecDict['subjects'] = ['customer', 'employee', 'person'];
const AREA: MetricSpecDict['subjects'] = ['store', 'zone'];

function metric(partial: Partial<MetricSpecDict> & Pick<MetricSpecDict, 'key' | 'value_type' | 'subjects' | 'label_en' | 'label_id'>): MetricSpecDict {
  return {
    priority: 'P0',
    description: `${partial.label_en} description`,
    unit: null,
    min_value: null,
    max_value: null,
    enum_values: [],
    operators: partial.value_type === 'bool' ? BOOL_OPS : partial.value_type === 'number' ? NUM_OPS : ['==', '!=', 'in'],
    requires_zone_scope: false,
    zone_types: [],
    feature_flag: null,
    ...partial,
  };
}

export const METRICS: MetricSpecDict[] = [
  metric({ key: 'outside_assigned_zone', value_type: 'bool', subjects: ['employee'], label_en: 'Outside assigned zone', label_id: 'Di luar zona tugas' }),
  metric({ key: 'phone_use', value_type: 'bool', subjects: PEOPLE, label_en: 'Using phone', label_id: 'Menggunakan ponsel' }),
  metric({
    key: 'activity_state',
    value_type: 'enum',
    subjects: PEOPLE,
    label_en: 'Activity state',
    label_id: 'Status aktivitas',
    enum_values: [
      'working',
      'walking',
      'standing',
      'sitting',
      'idle',
      'eating',
      'using_phone',
      'outside_zone',
      'queueing',
      'drinking',
      'carrying_food',
      'carrying_drink',
    ],
  }),
  metric({ key: 'in_zone', value_type: 'bool', subjects: PEOPLE, label_en: 'Inside zone', label_id: 'Berada di zona', requires_zone_scope: true }),
  metric({ key: 'occupancy_count', value_type: 'number', subjects: AREA, label_en: 'Occupancy (people)', label_id: 'Okupansi (orang)', unit: 'people', min_value: 0, max_value: 100000 }),
  metric({ key: 'occupancy_pct', value_type: 'number', subjects: AREA, label_en: 'Occupancy (% of capacity)', label_id: 'Okupansi (% kapasitas)', unit: '%', min_value: 0, max_value: 1000 }),
  metric({ key: 'density', value_type: 'number', subjects: ['zone'], label_en: 'Density (people/m²)', label_id: 'Kepadatan (orang/m²)', unit: 'people/m2', min_value: 0, max_value: 20 }),
  metric({ key: 'queue_length', value_type: 'number', subjects: ['zone'], label_en: 'Queue length', label_id: 'Panjang antrean', unit: 'people', min_value: 0, max_value: 1000, zone_types: ['queue'] }),
  metric({ key: 'queue_wait_seconds', value_type: 'number', subjects: ['zone'], label_en: 'Estimated queue wait', label_id: 'Estimasi waktu tunggu', unit: 's', min_value: 0, max_value: 86400, zone_types: ['queue'] }),
  metric({ key: 'staff_count', value_type: 'number', subjects: AREA, label_en: 'Staff present', label_id: 'Staf hadir', unit: 'people', min_value: 0, max_value: 10000 }),
  metric({ key: 'customer_count', value_type: 'number', subjects: AREA, label_en: 'Customers present', label_id: 'Pelanggan hadir', unit: 'people', min_value: 0, max_value: 100000 }),
  metric({ key: 'bottleneck', value_type: 'bool', subjects: AREA, label_en: 'Bottleneck', label_id: 'Titik kemacetan', priority: 'P1' }),
  metric({ key: 'outside_food', value_type: 'bool', subjects: ['customer'], label_en: 'Outside food or drink', label_id: 'Makanan/minuman dari luar', priority: 'P2', feature_flag: 'outside_food' }),
  metric({ key: 'camera_offline', value_type: 'bool', subjects: ['camera'], label_en: 'Camera offline', label_id: 'Kamera offline', priority: 'P1' }),
  metric({ key: 'camera_blocked', value_type: 'bool', subjects: ['camera'], label_en: 'Lens blocked', label_id: 'Lensa tertutup', priority: 'P1' }),
  metric({ key: 'camera_moved', value_type: 'bool', subjects: ['camera'], label_en: 'Camera moved', label_id: 'Kamera bergeser', priority: 'P1' }),
  metric({ key: 'camera_low_light', value_type: 'bool', subjects: ['camera'], label_en: 'Low light', label_id: 'Cahaya kurang', priority: 'P1' }),
];

const EMPTY_SCOPE: RuleSpec['scope'] = { store_ids: [], camera_ids: [], zone_ids: [], zone_types: [], roles: [] };
const DEFAULT_ACTIONS: RuleSpec['actions'] = [
  { channel: 'in_app', target: null, notify_on_resolve: false },
  { channel: 'telegram', target: null, notify_on_resolve: false },
];

function spec(partial: Partial<RuleSpec> & Pick<RuleSpec, 'name' | 'subject' | 'metric' | 'operator' | 'threshold'>): RuleSpec {
  return {
    description: null,
    enabled: true,
    duration_seconds: 0,
    grace_seconds: 3,
    cooldown_seconds: 300,
    schedule: { mode: 'always', windows: [] },
    scope: EMPTY_SCOPE,
    severity: 'medium',
    actions: DEFAULT_ACTIONS,
    template: null,
    ...partial,
  };
}

export const TEMPLATES: RuleTemplateDict[] = [
  {
    key: 'employee_outside_zone',
    priority: 'P0',
    name_en: 'Employee outside zone > 5 min',
    name_id: 'Karyawan di luar zona > 5 menit',
    starter: true,
    auto_create: true,
    spec: spec({
      name: 'Employee outside zone > 5 min',
      subject: 'employee',
      metric: 'outside_assigned_zone',
      operator: '==',
      threshold: true,
      duration_seconds: 300,
      grace_seconds: 5,
      cooldown_seconds: 900,
      schedule: { mode: 'shift', windows: [] },
      template: 'employee_outside_zone',
    }),
    description_en: 'Employee: outside assigned zone for more than 5 min during shift',
    description_id: 'Karyawan: di luar zona tugas selama lebih dari 5 mnt selama shift',
  },
  {
    key: 'employee_phone_use',
    priority: 'P0',
    name_en: 'Phone use > 3 min',
    name_id: 'Penggunaan ponsel > 3 menit',
    starter: true,
    auto_create: true,
    spec: spec({
      name: 'Phone use > 3 min',
      subject: 'employee',
      metric: 'phone_use',
      operator: '==',
      threshold: true,
      duration_seconds: 180,
      grace_seconds: 5,
      cooldown_seconds: 600,
      schedule: { mode: 'shift', windows: [] },
      template: 'employee_phone_use',
    }),
    description_en: 'Employee: using phone for more than 3 min during shift',
    description_id: 'Karyawan: menggunakan ponsel selama lebih dari 3 mnt selama shift',
  },
  {
    key: 'store_occupancy_high',
    priority: 'P0',
    name_en: 'Occupancy > 80%',
    name_id: 'Okupansi > 80%',
    starter: true,
    auto_create: true,
    spec: spec({
      name: 'Occupancy > 80%',
      subject: 'store',
      metric: 'occupancy_pct',
      operator: '>',
      threshold: 80,
      duration_seconds: 60,
      grace_seconds: 10,
      cooldown_seconds: 900,
      schedule: { mode: 'opening_hours', windows: [] },
      severity: 'high',
      template: 'store_occupancy_high',
    }),
    description_en: 'Store: occupancy (% of capacity) above 80% for more than 1 min during opening hours',
    description_id: 'Toko: okupansi (% kapasitas) lebih dari 80% selama lebih dari 1 mnt selama jam buka',
  },
  {
    key: 'outside_food',
    priority: 'P2',
    name_en: 'Outside food detected',
    name_id: 'Makanan dari luar terdeteksi',
    starter: true,
    auto_create: false,
    spec: spec({
      name: 'Outside food detected',
      enabled: false,
      subject: 'customer',
      metric: 'outside_food',
      operator: '==',
      threshold: true,
      duration_seconds: 10,
      cooldown_seconds: 1800,
      schedule: { mode: 'opening_hours', windows: [] },
      severity: 'low',
      actions: [{ channel: 'in_app', target: null, notify_on_resolve: false }],
      template: 'outside_food',
    }),
    description_en: 'Customer: outside food or drink for more than 10 s during opening hours',
    description_id: 'Pelanggan: makanan/minuman dari luar selama lebih dari 10 dtk selama jam buka',
  },
  {
    key: 'queue_long',
    priority: 'P0',
    name_en: 'Queue longer than 6 people for 2 min',
    name_id: 'Antrean lebih dari 6 orang selama 2 menit',
    starter: false,
    auto_create: false,
    spec: spec({
      name: 'Queue longer than 6 people for 2 min',
      subject: 'zone',
      metric: 'queue_length',
      operator: '>',
      threshold: 6,
      duration_seconds: 120,
      grace_seconds: 10,
      cooldown_seconds: 600,
      schedule: { mode: 'opening_hours', windows: [] },
      scope: { ...EMPTY_SCOPE, zone_types: ['queue'] },
      severity: 'high',
      template: 'queue_long',
    }),
    description_en: 'Zone: queue length above 6 people for more than 2 min during opening hours',
    description_id: 'Zona: panjang antrean lebih dari 6 orang selama lebih dari 2 mnt selama jam buka',
  },
];

export const CATALOG: RuleCatalog = {
  subjects: ['employee', 'customer', 'person', 'zone', 'store', 'camera'],
  operators: [
    { value: '>', label_en: 'above', label_id: 'lebih dari' },
    { value: '>=', label_en: 'at least', label_id: 'minimal' },
    { value: '<', label_en: 'below', label_id: 'kurang dari' },
    { value: '<=', label_en: 'at most', label_id: 'maksimal' },
    { value: '==', label_en: 'is', label_id: 'adalah' },
    { value: '!=', label_en: 'is not', label_id: 'bukan' },
    { value: 'in', label_en: 'is one of', label_id: 'salah satu dari' },
  ],
  metrics: METRICS,
  templates: TEMPLATES,
  channels: ['in_app', 'telegram', 'whatsapp', 'email', 'webhook'],
  schedule_modes: ['always', 'opening_hours', 'shift', 'custom'],
  zone_types: ['work', 'counter', 'queue', 'seating', 'entrance_line', 'staff_only', 'restricted', 'break_room', 'device'],
  feature_flags: { outside_food: false },
};

export function metricByKey(key: string): MetricSpecDict {
  const m = METRICS.find((x) => x.key === key);
  if (!m) throw new Error(`unknown metric ${key}`);
  return m;
}

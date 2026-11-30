import {
  isHiddenProjectLinePermissionKey,
  isLegacySharedProjectPermissionKey,
} from '@/lib/projectLinePermissionKeys';

const LINE_PROJECT_SUB_FEATURES = [
  'reports',
  'workload',
  'timesheet',
  'files',
  'documents',
  'proposal',
  'costs',
  'safety',
  'warranties',
  'fieldwork',
] as const;

const LINE_PROJECT_PREFIXES = ['business:construction:projects', 'business:rm:projects'] as const;

const LINE_PROJECT_SUB_KEYS = LINE_PROJECT_PREFIXES.flatMap((prefix) => [
  ...LINE_PROJECT_SUB_FEATURES.flatMap((feat) => [
    `${prefix}:${feat}:read`,
    `${prefix}:${feat}:write`,
  ]),
  `${prefix}:proposal:approve`,
  `${prefix}:proposal:delete`,
  `${prefix}:warranties:costs:read`,
  `${prefix}:fieldwork:review`,
  `${prefix}:members:write`,
  `${prefix}:owner:write`,
]);

/** Permissions that are enforced in the app (not [WIP] in the UI). */
export const IMPLEMENTED_PERMISSIONS = new Set([
  'users:read',
  'users:write',
  'timesheet:read',
  'timesheet:write',
  'timesheet:approve',
  'timesheet:unrestricted_clock',
  'clients:read',
  'clients:write',
  'inventory:read',
  'inventory:write',
  'reviews:read',
  'reviews:admin',
  'training:access',
  'training:dashboard:read',
  'training:admin:read',
  'training:admin:write',
  'training:manage',
  'hr:access',
  'hr:users:read',
  'hr:users:write',
  'hr:users:view:general',
  'hr:users:edit:general',
  'hr:users:view:job',
  'hr:users:edit:job',
  'hr:users:view:job:compensation',
  'hr:users:view:docs',
  'hr:users:edit:docs',
  'hr:users:view:timesheet',
  'hr:users:edit:timesheet',
  'hr:users:view:loans',
  'hr:users:edit:loans',
  'hr:users:view:training',
  'hr:users:edit:training',
  'hr:users:view:assets',
  'hr:users:edit:assets',
  'hr:users:view:reports',
  'hr:users:edit:reports',
  'hr:users:view:permissions',
  'hr:users:view:activity',
  'hr:users:edit:permissions',
  'hr:pending:read',
  'hr:onboarding:read',
  'hr:onboarding:write',
  'hr:attendance:read',
  'hr:attendance:write',
  'hr:community:read',
  'hr:community:write',
  'hr:reviews:admin',
  'hr:timesheet:read',
  'hr:timesheet:write',
  'hr:timesheet:approve',
  'hr:timesheet:unrestricted_clock',
  'hr:offboarding:read',
  'hr:offboarding:write',
  'settings:access',
  'settings:lookup_lists:read',
  'settings:lookup_lists:write',
  'settings:files_assets:read',
  'settings:files_assets:write',
  'settings:permission_templates:read',
  'settings:permission_templates:write',
  'settings:terms_templates:read',
  'settings:terms_templates:write',
  'settings:auto_tasks:read',
  'settings:auto_tasks:write',
  'documents:access',
  'documents:read',
  'documents:write',
  'documents:delete',
  'documents:move',
  'document_hub:builder:read',
  'document_hub:builder:write',
  'document_hub:signature_requests:read',
  'document_hub:signature_requests:write',
  'document_hub:signature_editor:read',
  'document_hub:signature_editor:write',
  'document_hub:backgrounds:read',
  'document_hub:backgrounds:write',
  'document_hub:templates:read',
  'document_hub:templates:write',
  'documents:signatures:block_access',
  'documents:signatures:manage',
  'settings:document_backgrounds:read',
  'settings:document_backgrounds:write',
  'settings:document_templates:read',
  'settings:document_templates:write',
  'fleet:access',
  'fleet:dashboard:read',
  'fleet:vehicles:read',
  'fleet:vehicles:write',
  'fleet:vehicles:general:read',
  'fleet:vehicles:general:write',
  'fleet:vehicles:inspections:read',
  'fleet:vehicles:inspections:write',
  'fleet:vehicles:work_orders:read',
  'fleet:vehicles:work_orders:write',
  'fleet:vehicles:compliance:read',
  'fleet:vehicles:compliance:write',
  'fleet:vehicles:history:read',
  'fleet:work_orders:read',
  'fleet:work_orders:write',
  'fleet:work_orders:general:read',
  'fleet:work_orders:general:write',
  'fleet:work_orders:costs:read',
  'fleet:work_orders:costs:write',
  'fleet:work_orders:files:read',
  'fleet:work_orders:files:write',
  'fleet:work_orders:activity:read',
  'fleet:work_orders:assign',
  'fleet:inspections:read',
  'fleet:inspections:write',
  'fleet:inspections:schedules:read',
  'fleet:inspections:schedules:write',
  'fleet:inspections:execution:read',
  'fleet:inspections:execution:write',
  'company_assets:access',
  'fleet:equipment:read',
  'fleet:equipment:write',
  'fleet:equipment:general:read',
  'fleet:equipment:general:write',
  'fleet:equipment:work_orders:read',
  'fleet:equipment:work_orders:write',
  'fleet:equipment:history:read',
  'company_cards:read',
  'company_cards:write',
  'fuel_cards:read',
  'fuel_cards:write',
  'properties:access',
  'properties:dashboard:read',
  'properties:company:read',
  'properties:company:write',
  'properties:family:read',
  'properties:family:write',
  'properties:documents:read',
  'properties:documents:write',
  'properties:permits:read',
  'properties:permits:write',
  'inventory:suppliers:read',
  'inventory:suppliers:write',
  'inventory:suppliers:overview:read',
  'inventory:suppliers:overview:write',
  'inventory:suppliers:contacts:read',
  'inventory:suppliers:contacts:write',
  'inventory:suppliers:products:read',
  'inventory:suppliers:products:write',
  'inventory:products:read',
  'inventory:products:write',
  'inventory:products:details:read',
  'inventory:products:details:write',
  'inventory:products:usage:read',
  'inventory:products:related:read',
  'inventory:products:related:write',
  'product:metals:access',
  'metals:customers:read',
  'metals:customers:write',
  'metals:customers:overview:read',
  'metals:customers:general:read',
  'metals:customers:general:write',
  'metals:customers:contacts:read',
  'metals:customers:contacts:write',
  'metals:customers:files:read',
  'metals:customers:files:write',
  'metals:customers:sites:read',
  'metals:customers:sites:write',
  'metals:customers:notes:read',
  'metals:customers:notes:write',
  'metals:website:read',
  'metals:website:write',
  'metals:catalog:read',
  'metals:catalog:write',
  'metals:catalog:publish',
  'metals:catalog:settings:write',
  'metals:catalog:pricing:read',
  'metals:catalog:pricing:write',
  'business:customers:read',
  'business:customers:write',
  'business:customers:overview:read',
  'business:customers:general:read',
  'business:customers:general:write',
  'business:customers:contacts:read',
  'business:customers:contacts:write',
  'business:customers:files:read',
  'business:customers:files:write',
  'business:customers:sites:read',
  'business:customers:sites:write',
  'business:customers:notes:read',
  'business:customers:notes:write',
  'business:customers:opportunities:read',
  'business:customers:opportunities:write',
  'business:customers:projects:read',
  'business:customers:projects:write',
  'business:projects:read',
  'business:projects:write',
  'business:construction:projects:read',
  'business:construction:projects:write',
  'business:construction:projects:read:all',
  'business:rm:projects:read',
  'business:rm:projects:write',
  'business:rm:projects:read:all',
  'business:projects:members:write',
  'business:projects:reports:read',
  'business:projects:reports:write',
  'business:projects:workload:read',
  'business:projects:workload:write',
  'business:projects:timesheet:read',
  'business:projects:timesheet:write',
  'business:projects:files:read',
  'business:projects:files:write',
  'business:projects:documents:read',
  'business:projects:documents:write',
  'business:projects:proposal:read',
  'business:projects:proposal:write',
  'business:projects:costs:read',
  'business:projects:costs:write',
  'business:projects:safety:read',
  'business:projects:safety:write',
  'business:projects:warranties:read',
  'business:projects:warranties:write',
  'business:projects:warranties:costs:read',
  'sales:access',
  'sales:quotations:read',
  'sales:quotations:write',
  ...LINE_PROJECT_SUB_KEYS,
]);

/** Permissions hidden from permission UIs (retired tabs, unused area gates). */
export function isHiddenPermissionKey(key: string): boolean {
  if (key === 'inventory:access') return true;
  if (key === 'company_assets:access') return true;
  if (key === 'documents:access') return true;
  if (key === 'hr:access') return true;
  if (key === 'fleet:access') return true;
  if (key === 'training:access' || key === 'training:manage') return true;
  if (key === 'settings:access') return true;
  if (key === 'properties:access') return true;
  if (key === 'documents:delete' || key === 'documents:move') return true;
  if (isHiddenProjectLinePermissionKey(key)) return true;
  if (key === 'fleet:read' || key === 'fleet:write' || key === 'fleet:manage') return true;
  if (key === 'equipment:read' || key === 'equipment:write' || key === 'equipment:manage') return true;
  if (key === 'work_orders:read' || key === 'work_orders:write' || key === 'work_orders:assign') return true;
  if (key === 'inspections:read' || key === 'inspections:write') return true;
  if (key === 'users:read' || key === 'users:write') return true;
  if (
    key === 'timesheet:read' ||
    key === 'timesheet:write' ||
    key === 'timesheet:approve' ||
    key === 'timesheet:unrestricted_clock'
  ) {
    return true;
  }
  if (key === 'reviews:read' || key === 'reviews:admin') return true;
  return false;
}

/** Legacy/shared project permissions (hidden in line UIs; retired as access grants). */
export function isLegacyProjectPermissionKey(key: string): boolean {
  return isLegacySharedProjectPermissionKey(key);
}

/** Construction line permissions (Production (Sales) in sidebar). */
export function isConstructionProjectPermissionKey(key: string): boolean {
  return key.startsWith('business:construction:');
}

/** Repairs & Maintenance line permissions. */
export function isRepairsProjectPermissionKey(key: string): boolean {
  return key.startsWith('business:rm:');
}

/** Backward-compatible union helper for project-related business permissions. */
export function isBusinessProjectPermissionKey(key: string): boolean {
  return (
    isLegacyProjectPermissionKey(key) ||
    isConstructionProjectPermissionKey(key) ||
    isRepairsProjectPermissionKey(key)
  );
}

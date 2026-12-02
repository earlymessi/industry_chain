export const SUPPLY_SELECTION_KEY = 'metaforge.supply-dashboard.selection.v1'

export function readSupplySelection(storage) {
  try {
    const value = JSON.parse(storage.getItem(SUPPLY_SELECTION_KEY) || 'null')
    if (!value || typeof value.recordId !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(value.recordId) || !Number.isInteger(value.solutionId) || value.solutionId < 1) return null
    return { recordId: value.recordId, solutionId: value.solutionId }
  } catch { return null }
}

export function saveSupplySelection(storage, recordId, solutionId) {
  try { storage.setItem(SUPPLY_SELECTION_KEY, JSON.stringify({ recordId, solutionId })) } catch { /* Viewing still works when storage is unavailable. */ }
}

export function chooseSupplySolution(record, preferred) {
  return record.payload.solutions.find(s => s.id === Number(preferred))?.id
    ?? record.payload.solutions.find(s => s.id === record.payload.selected_solution_id)?.id
    ?? record.payload.solutions[0]?.id
}

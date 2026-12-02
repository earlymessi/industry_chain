<script setup>
import { computed } from 'vue'
import { context, localInput, offsetFromLocal } from '../utils/businessTime'
import { useResultsStore } from '../stores/useResultsStore'
const props = defineProps({ modelValue: { default: null }, sourceUnit: { default: 'hours' }, originAt: { default: null } })
const emit = defineEmits(['update:modelValue', 'change'])
const store = useResultsStore()
const value = computed({ get: () => localInput(props.modelValue, props.sourceUnit, props.originAt ?? store.currentPlanOriginAt ?? context.origin), set: n => { const v = offsetFromLocal(n, props.sourceUnit, props.originAt ?? store.currentPlanOriginAt ?? context.origin); emit('update:modelValue', v); emit('change', v) } })
</script>
<template><el-date-picker v-model="value" type="datetime" value-format="YYYY-MM-DDTHH:mm" format="MM-DD HH:mm" placeholder="日期和时分" style="width:100%" /></template>

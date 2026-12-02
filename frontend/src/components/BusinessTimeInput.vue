<script setup>
import { computed } from 'vue'
import { minutes, fromMinutes } from '../utils/businessTime'
defineOptions({ inheritAttrs: false })
const props = defineProps({ modelValue: { default: null }, sourceUnit: { default: 'hours' }, min: Number, max: Number, step: Number, precision: Number })
const emit = defineEmits(['update:modelValue', 'change'])
const value = computed({ get: () => minutes(props.modelValue, props.sourceUnit), set: n => emit('update:modelValue', fromMinutes(n, props.sourceUnit)) })
</script>
<template>
  <el-input-number v-bind="$attrs" v-model="value" :min="min == null ? undefined : min === 0 ? 0 : 0.001" :max="max == null ? undefined : minutes(max, sourceUnit)" :step="1" :precision="3" @change="(n, old) => emit('change', fromMinutes(n, sourceUnit), fromMinutes(old, sourceUnit))" />
</template>

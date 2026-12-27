<script setup>
import { computed } from 'vue'
import { highlightParts } from '../utils/search'

const props = defineProps({ text:{ type:String, required:true }, terms:{ type:Array, required:true }, preview:Boolean })
const parts = computed(() => highlightParts(props.text, props.terms, props.preview))
</script>

<template>
  <template v-for="(part, i) in parts" :key="i"><mark v-if="part.hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template>
</template>

<style scoped>
mark { color:inherit; background:#ffe5a6; border-radius:3px }
</style>

<script setup>
import voiceDemo from '../../examples/voice-demo.mp4?url'
import { useRouter } from '../router'

const { push } = useRouter()
</script>

<template>
  <main class="page replay-guide">
    <h1>多模态使用教程</h1>
    <p class="lead">用一段有声视频练习导入、转写和整理。</p>
    <section class="card sample">
      <h2>用 8 秒中文示例试转写</h2>
      <video :src="voiceDemo" controls preload="metadata" aria-label="有中文旁白的演示视频"></video>
      <p>下载示例后，在回放整理页选择这段视频。</p>
      <div class="actions"><a class="cite" :href="voiceDemo" download="课迹-中文有声示例.mp4">下载中文有声示例（MP4）</a>
        <a class="cite" href="/replay" @click.prevent="push('/replay')">打开回放整理 →</a></div>
    </section>
    <section class="card">
      <h2>从视频到学习任务</h2>
      <ol>
        <li>展开「导入一讲视频」，选择视频，填写所属课程和回放标题。</li>
        <li>点击「从视频声音生成字幕」，等本机转写完成。选择「校验并预览字幕」，核对后点击「确认导入字幕」。</li>
        <li>选择整理方式，按需附上课件，再生成摘要。模型会收到所选来源及整份所选课件。</li>
        <li>点击时间核对原文，勾选知识点并确认成学习任务，回到看板查看。</li>
      </ol>
      <a class="cite" href="/settings/ai" @click.prevent="push('/settings/ai')">打开 AI 服务设置 →</a>
    </section>
    <details><summary>视频没有声音怎么办？</summary>
      <p>新导入只从视频声音生成字幕，不提取画面。请换用有人声的视频。转写在本机完成，生成摘要才需要配置模型。</p>
    </details>
    <details><summary>如何给只有画面的旧回放补字幕？</summary>
      <p>打开旧回放，展开「为这条回放添加字幕」，选择原视频转写或导入已有字幕。核对后保存并打开联合回放，原回放和历史摘要仍保留。</p>
    </details>
    <details><summary>如何合并多条回放？</summary>
      <p>在已保存回放中勾选至少两条，选择所属课程后合并。跨课程时先切换到「全部课程」。引用时间仍对应各自的原始回放。</p>
    </details>
  </main>
</template>

<style scoped>
.replay-guide { max-width: 980px; }
.replay-guide .card { margin: 16px 0; padding: clamp(16px, 3vw, 28px); }
.replay-guide h2 { margin-top: 0; }
.replay-guide li { margin-bottom: 8px; }
.replay-guide li, .replay-guide p { line-height: 1.75; }
.replay-guide ul, .replay-guide ol { padding-inline-start: 1.5rem; }
.replay-guide video { width: min(100%, 360px); border-radius: 6px; background: #20242b; }
@media (min-width: 820px) {
  .sample { display: grid; grid-template-columns: minmax(0, 1fr) 42%; column-gap: 24px; align-content: center; }
  .sample video { grid-column: 2; grid-row: 1 / 4; align-self: center; }
  .sample h2 { align-self: end; }
  .sample p { align-self: center; }
  .sample .actions { align-self: start; margin-top: 0; }
}
</style>

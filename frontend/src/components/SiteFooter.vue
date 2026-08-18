<template>
  <footer class="site-footer">
    <a
      href="https://beian.miit.gov.cn"
      target="_blank"
      rel="noopener noreferrer"
    >
      赣ICP备2026019589号-1
    </a>
  </footer>
</template>

<style scoped lang="scss">
.site-footer {
  flex-shrink: 0;
  width: 100%;
  padding: 14px 16px;
  text-align: center;
  font-size: 13px;
  line-height: 20px;
  color: var(--color-stone-500);

  a {
    color: inherit;

    &:hover {
      color: var(--color-amber-600);
    }
  }
}
</style>

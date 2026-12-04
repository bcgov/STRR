<script setup lang="ts">
const { $resetFees } = useConnectFeeStore()

// clear the fees when the user leaves the form, so they don't show when it's reopened
onUnmounted($resetFees)
</script>

<template>
  <div class="app-container" data-testid="connect-form-layout">
    <ConnectHeader />
    <ConnectSystemBanner />
    <ConnectBreadcrumb />
    <main class="app-inner-container app-body">
      <div class="flex flex-col lg:flex-row">
        <div class="grow">
          <slot />
        </div>
        <aside class="sticky bottom-0 z-10 w-full lg:static lg:mt-[96px] lg:w-[340px] lg:px-5">
          <div class="lg:sticky lg:top-10">
            <ConnectFeeWidget />
            <ConnectFeeInfoAmount class="my-2 md:mt-5 lg:w-[320px]" />
          </div>
        </aside>
      </div>
    </main>
    <ConnectButtonControl />
    <ConnectFooter />
  </div>
</template>

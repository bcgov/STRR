import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { onUnmounted } from 'vue'
import ConnectFormLayout from '../../app/layouts/connect-form.vue'

const $resetFees = vi.fn()

vi.stubGlobal('onUnmounted', onUnmounted)
vi.stubGlobal('useConnectFeeStore', () => ({ $resetFees }))

describe('connect-form layout', () => {
  it('clears the fees when the form is left', () => {
    const wrapper = mount(ConnectFormLayout, { shallow: true })
    expect($resetFees).not.toHaveBeenCalled()
    wrapper.unmount()
    expect($resetFees).toHaveBeenCalledOnce()
  })
})

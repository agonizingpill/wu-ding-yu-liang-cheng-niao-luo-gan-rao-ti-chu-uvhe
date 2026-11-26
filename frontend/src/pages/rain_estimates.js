import {workspace} from '../workspace.js';

const page = {
  title: '并排秤校准与真雨估算',
  module: '配对校准 / 待核估算',
  caption: '并排秤校准与鸟落窗真雨估算',
  detail: '给并排两台秤配对，用至少十对确认无干扰的同分钟读数校准。迟到的对照记录也按采集分钟补配；缺干净对照或校准不足就待核，证据齐了才把估出的真雨计入雨列。校准窗或对照窗撤回，受影响的估算退回待核。撤回先于签发完成时签发退单；已签雨列在工作台保留原数并标待更正。',
  path: '/rain_estimates',
  columns: [
    {name: 'code', label: '估算号'},
    {name: 'window_code', label: '嫌疑窗'},
    {name: 'gauge', label: '秤架'},
    {name: 'minute', label: '采集分钟'},
    {name: 'comparison_code', label: '补配对照窗'},
    {name: 'calibration_count', label: '干净校准对数'},
    {name: 'estimated_mm', label: '估出真雨 mm'},
    {name: 'status', label: '核对状态'},
    {name: 'reason', label: '待核/撤回原因'}
  ],
  layout: 'flip',
  view: 'stack',
  actions: [
    {
      name: 'pair_gauges',
      label: '配对并排两台秤',
      path: '/gauge_pairs/pair-gauges',
      fields: [
        {name: 'code', label: '配对编号', kind: 'text', initial: 'PAIR-26'},
        {name: 'gauge_a', label: '第一台秤', kind: 'text', initial: 'G-SCI'},
        {name: 'gauge_b', label: '并排对照秤', kind: 'text', initial: 'G-ART'}
      ],
      help: '配对后才可以按同分钟寻找对照和校准读数。',
      roles: ['operator', 'reviewer'],
      success: '配对已写入'
    },
    {
      name: 'confirm_clean',
      label: '确认同分钟读数无干扰',
      path: '/weight_windows/confirm-clean',
      fields: [
        {name: 'window_code', label: '原始窗号', kind: 'text', initial: 'W-CLEAN'},
        {name: 'clean', label: '确认干净', kind: 'bool', initial: true}
      ],
      help: '干净读数可作为校准对或迟到对照；撤回请使用下方撤回动作。',
      roles: ['operator', 'reviewer'],
      success: '已确认'
    },
    {
      name: 'estimate_rain',
      label: '生成/补算真雨估算',
      path: '/rain_estimates/estimate-rain',
      fields: [
        {name: 'code', label: '估算号', kind: 'text', initial: 'EST-26'},
        {name: 'window_code', label: '鸟落嫌疑窗', kind: 'text', initial: 'W-PULSE'}
      ],
      help: '不足十对干净校准或缺干净同分钟对照时，状态保持“待核”。',
      roles: ['operator', 'reviewer'],
      success: '已补算'
    },
    {
      name: 'recheck_estimate',
      label: '证据补齐后重核',
      path: '/rain_estimates/recheck-estimate',
      fields: [
        {name: 'code', label: '估算号', kind: 'text', initial: 'EST-26'}
      ],
      help: '迟到记录通常会自动补配；此按钮用于人工要求重新核算。',
      roles: ['operator', 'reviewer'],
      success: '已重核'
    },
    {
      name: 'withdraw_window',
      label: '撤回校准窗/对照窗',
      path: '/weight_windows/withdraw-window',
      fields: [
        {name: 'window_code', label: '要撤回的窗号', kind: 'text', initial: 'W-CLEAN'},
        {name: 'reason', label: '撤回原因', kind: 'text', required: false, initial: '纸本校核发现干扰'}
      ],
      help: '若撤回先于签发完成，签发单会被退回；若雨列已签，原数保留并标“待更正”。',
      roles: ['reviewer'],
      success: '已撤回并联动处理'
    }
  ]
};

export const {title} = page;
export const key = 'rain_estimates';
export async function render(root, role) {
  await workspace(root, role, page);
}

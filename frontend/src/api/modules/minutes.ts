// ============================================================
// 纪要 API — 查询最新/指定版本纪要、版本列表、切换模板重新生成、单条查询
// ============================================================

import { request } from '../request'
import type {
  ApiResponse,
  Minutes,
  MinutesTemplate,
  MeetingMinutesData,
} from '../types'

export interface GetMinutesParams {
  template?: MinutesTemplate
  version?: number
}

export const minutesApi = {
  /**
   * 查询会议最新纪要及版本列表
   * 后端 GET /minutes/{meeting_id}?template=&version=
   */
  async getMinutes(meetingId: string, params?: GetMinutesParams): Promise<MeetingMinutesData> {
    const query: Record<string, string | number> = {}
    if (params?.template) query.template = params.template
    if (params?.version !== undefined && params?.version !== null) query.version = params.version
    const resp = await request.get<ApiResponse<MeetingMinutesData>>(`/minutes/${meetingId}`, {
      params: query,
    })
    if (resp.data.status_code === 200) return resp.data.data
    throw new Error(resp.data.status_message)
  },

  /**
   * 切换模板 / 重新生成纪要（返回 generating 记录，需轮询 getMinutes）
   * 后端 POST /minutes/{meeting_id}/regenerate，body { template }
   * 会议未结束（ACTIVE/END_AND_ANALYZE）返回 409
   */
  async regenerate(meetingId: string, template: MinutesTemplate): Promise<Minutes> {
    const resp = await request.post<ApiResponse<Minutes>>(`/minutes/${meetingId}/regenerate`, {
      template,
    })
    if (resp.data.status_code === 200) return resp.data.data
    throw new Error(resp.data.status_message)
  },

  /**
   * 查询单条纪要
   * 后端 GET /minutes/detail/{minutes_id}
   */
  async getMinutesDetail(minutesId: string): Promise<Minutes> {
    const resp = await request.get<ApiResponse<Minutes>>(`/minutes/detail/${minutesId}`)
    if (resp.data.status_code === 200) return resp.data.data
    throw new Error(resp.data.status_message)
  },
}

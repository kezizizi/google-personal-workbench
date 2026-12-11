import { createContext, useContext } from "react";

export interface LeaveGuardConfig {
  isDirty: boolean;
  onSaveAndLeave: () => Promise<boolean>;
  /** 「不保存，离开」时丢弃未保存修改；不能只依赖卸载，连续两次 hashchange 可能被合并成一次渲染而不卸载页面。 */
  onDiscard?: () => void;
}

export interface LeaveGuardContextValue {
  setGuard: (config: LeaveGuardConfig | null) => void;
  requestNavigate: (action: () => void) => void;
}

export const LeaveGuardContext = createContext<LeaveGuardContextValue>({
  setGuard: () => {},
  requestNavigate: (action) => action(),
});

export function useLeaveGuard() {
  return useContext(LeaveGuardContext);
}

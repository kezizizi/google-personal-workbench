import { createContext, useContext } from "react";

export interface LeaveGuardConfig {
  isDirty: boolean;
  onSaveAndLeave: () => Promise<boolean>;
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

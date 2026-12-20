export type PcStatus = "online" | "busy" | "stale" | "offline" | "maintenance";

export type Section = "dashboard" | "map" | "bookings" | "clients" | "catalog" | "analytics" | "cash" | "settings";

export type Workstation = {
  relayOffPending?: boolean;
  transferReserved?: boolean;
  relaySettings?: import("./api/types").RelaySettings | null;
  equipmentType?: "pc" | "xbox";
  id: string;
  name: string;
  group: string;
  status: PcStatus;
  client?: string;
  clientId?: string;
  tariff?: string;
  session?: string;
  sessionId?: string;
  lastSeen?: string;
  clientVersion?: string;
  clientUpdateResult?: string;
  position?: number | null;
  mapPosition?: import("./api/types").MapPosition | null;
  groupId?: string | null;
  deviceId?: string;
  macAddress?: string | null;
  installationBound?: boolean;
  windowsRestrictions?: {
    zoneId: string | null;
    appliedVersion?: string | null;
    failedVersion?: string | null;
    failedReason?: string | null;
  };
  sessionSnapshot?: import("./api/types").BackendSessionSnapshot | null;
};

export type Client = {
  id: string;
  nickname: string;
  phone: string;
  balance: number;
  bonus: number;
  category: string;
  clientGroupId?: string | null;
};

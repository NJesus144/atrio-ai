import { Socket } from "node:net";

Socket.prototype.connect = () => {
  throw new Error("Network access is blocked in tests");
};

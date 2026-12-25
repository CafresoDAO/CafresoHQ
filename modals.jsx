/* modals.jsx — barrel for the modal components (split into modals/). */
import { Modal } from './modals/base.jsx';
import { HireModal } from './modals/hire.jsx';
import { HermesImport } from './modals/hermes-import.jsx';
import { SettingsModal } from './modals/settings.jsx';
import { FurnishModal, InboxModal, MeetingRoomModal, WorkflowModal } from './modals/collab.jsx';
import { STARTER_TASKS, StarterCards, StarterTasksModal, buildStarterTask, canSearchFor } from './modals/starter.jsx';
import { DeliverySheet } from './modals/delivery.jsx';

const CafresoHQModals = { Modal, HireModal, HermesImport, SettingsModal, WorkflowModal, MeetingRoomModal, InboxModal, FurnishModal,
  StarterTasksModal, StarterCards, STARTER_TASKS, buildStarterTask, canSearchFor, DeliverySheet };

export { CafresoHQModals };

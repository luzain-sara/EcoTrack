// Bundled by render.test.mjs so single dashboard components can be rendered with sample data.
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import AssignmentPanel from '../../src/components/fleet/AssignmentPanel'
import AssistancePanel from '../../src/components/fleet/AssistancePanel'
import { CapacityBar } from '../../src/components/fleet/FleetBits'
import RecommendationPanel from '../../src/components/fleet/RecommendationPanel'
import RequestDetail from '../../src/components/fleet/RequestDetail'
import RequestQueue from '../../src/components/fleet/RequestQueue'
import TruckDetail from '../../src/components/fleet/TruckDetail'
import TruckList from '../../src/components/fleet/TruckList'
import LocationSharing from '../../src/components/fleet/driver/LocationSharing'
import { History, OpenAssistance } from '../../src/components/fleet/driver/Lists'
import TaskCard from '../../src/components/fleet/driver/TaskCard'
import DriverTruckCard from '../../src/components/fleet/driver/TruckCard'
import SimulatorPanel from '../../src/components/fleet/SimulatorPanel'

const components = {
  AssignmentPanel, AssistancePanel, CapacityBar, RecommendationPanel, RequestDetail, RequestQueue, TruckDetail, TruckList,
  LocationSharing, History, OpenAssistance, TaskCard, DriverTruckCard, SimulatorPanel,
}

/** Server-renders one component by name (the test file is plain .mjs and cannot contain JSX). */
export function renderComponent(name, props) {
  return renderToStaticMarkup(createElement(components[name], props))
}

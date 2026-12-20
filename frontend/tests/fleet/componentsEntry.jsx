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

const components = { AssignmentPanel, AssistancePanel, CapacityBar, RecommendationPanel, RequestDetail, RequestQueue, TruckDetail, TruckList }

/** Server-renders one component by name (the test file is plain .mjs and cannot contain JSX). */
export function renderComponent(name, props) {
  return renderToStaticMarkup(createElement(components[name], props))
}

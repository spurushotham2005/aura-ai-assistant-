import React from 'react';
import {
  CheckCircle2,
  Code2,
  Compass,
  FileText,
} from 'lucide-react';

const ICON_MAP = {
  compass: Compass,
  'file-text': FileText,
  'code-2': Code2,
  'check-circle-2': CheckCircle2,
};

export function AgentIcon({ icon, size = 16, color }) {
  if (!icon || icon === 'core' || icon === 'sparkles' || icon === 'auto' || icon === 'none') {
    return null;
  }
  const IconComponent = ICON_MAP[icon];
  if (!IconComponent) return null;
  return <IconComponent size={size} style={color ? { color } : undefined} />;
}

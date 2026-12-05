{{- define "application.fullname" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]*[a-z0-9])?$" .Release.Name) -}}
{{- fail "release name must contain only lowercase letters, digits, and interior hyphens" -}}
{{- end -}}
{{- printf "app-%s" .Release.Name -}}
{{- end }}

{{- define "application.selectorLabels" -}}
app.kubernetes.io/instance: {{ .Release.Name | quote }}
app.kubernetes.io/component: http
{{- end }}

{{- define "application.labels" -}}
{{- $name := regexReplaceAll "[^a-z0-9]+" (lower .Values.applicationName) "-" -}}
app.kubernetes.io/name: {{ $name | trunc 63 | trimSuffix "-" | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service | quote }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | quote }}
{{ include "application.selectorLabels" . }}
{{- end }}

{{- define "application.image" -}}
{{- $image := .Values.image -}}
{{- if $image.digest -}}
{{- printf "%s@%s" $image.repository $image.digest -}}
{{- else -}}
{{- printf "%s:%s" $image.repository $image.tag -}}
{{- end -}}
{{- end }}

{{- define "application.httpProbe" -}}
httpGet:
  path: {{ .path | quote }}
  port: http
{{ toYaml .timing }}
{{- end }}

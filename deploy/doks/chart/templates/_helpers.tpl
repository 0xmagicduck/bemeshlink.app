{{- define "brumesh.image" -}}
{{- required "Set image to the release image digest" .Values.image -}}
{{- end -}}

{{- define "brumesh.security" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end -}}

{{- define "brumesh.podSecurity" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
fsGroup: 10001
fsGroupChangePolicy: OnRootMismatch
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- define "brumesh.appVolumes" -}}
- name: state
  persistentVolumeClaim:
    claimName: brumesh-state
- name: app-config
  secret:
    secretName: brumesh-config
    defaultMode: 0440
- name: tmp
  emptyDir:
    sizeLimit: 2Gi
{{- end -}}

{{- define "brumesh.appMounts" -}}
- {name: state, mountPath: /srv/brumesh}
- {name: app-config, mountPath: /etc/brumesh, readOnly: true}
- {name: tmp, mountPath: /tmp}
{{- end -}}

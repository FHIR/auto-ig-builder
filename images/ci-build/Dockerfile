FROM ubuntu:22.04

RUN apt-get update
RUN apt-get install -y openssh-server supervisor curl jq python3-minimal git

RUN mkdir /var/run/sshd
RUN useradd -m -r -s /bin/bash fhir_upload && \
    mkdir /home/fhir_upload/reindex_queue && \
    chown -R fhir_upload. /home/fhir_upload/reindex_queue && \
    mkdir /home/fhir_upload/.ssh && \
    touch /home/fhir_upload/.ssh/authorized_keys && \
    chmod 700 /home/fhir_upload/.ssh && \
    chmod 400 /home/fhir_upload/.ssh/authorized_keys && \
    chown -R fhir_upload. /home/fhir_upload/.ssh/

VOLUME /home/fhir_upload/uploading

ADD publish publish-ig reindex prune-stale /home/fhir_upload/
RUN chown fhir_upload /home/fhir_upload/publish && chmod +x /home/fhir_upload/publish /home/fhir_upload/reindex /home/fhir_upload/prune-stale

COPY supervisord.conf /etc/supervisor/conf.d/supervisord.conf
COPY --chmod=755 ssh-dispatch /usr/local/bin/ssh-dispatch

EXPOSE 22
# The upload key may only run ssh-dispatch (publish or publish-ig), with no
# shell, pty or forwarding.
CMD echo "restrict,command=\"/usr/local/bin/ssh-dispatch\" $SSH_AUTHORIZED_KEY" > /home/fhir_upload/.ssh/authorized_keys && /usr/bin/supervisord -c /etc/supervisor/conf.d/supervisord.conf

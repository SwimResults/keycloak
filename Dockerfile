FROM quay.io/keycloak/keycloak:26.8.4 AS build
ENV KC_DB=postgres
ENV KC_HEALTH_ENABLED=true
COPY themes/swimresults/ /opt/keycloak/themes/swimresults/
COPY providers/*.jar /opt/keycloak/providers/
RUN /opt/keycloak/bin/kc.sh build

FROM quay.io/keycloak/keycloak:26.8.4
COPY --from=build /opt/keycloak/ /opt/keycloak/
ENTRYPOINT ["/opt/keycloak/bin/kc.sh"]
CMD ["start", "--optimized"]

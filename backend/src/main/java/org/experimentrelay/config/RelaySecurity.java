package org.experimentrelay.config;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpStatus;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.core.userdetails.User;
import org.springframework.security.core.userdetails.UserDetails;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.provisioning.InMemoryUserDetailsManager;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.HttpStatusEntryPoint;
import org.springframework.security.web.savedrequest.NullRequestCache;

@Configuration
public class RelaySecurity {
    @Bean
    PasswordEncoder passwordEncoder() {
        return new BCryptPasswordEncoder();
    }

    @Bean
    InMemoryUserDetailsManager users(@Value("${relay.group-mode}") boolean groupMode,
                                    @Value("${relay.group-users}") String settings,
                                    ObjectMapper json, PasswordEncoder encoder) throws Exception {
        if (!groupMode) {
            return new InMemoryUserDetailsManager();
        }
        Map<String, String> passwords = json.readValue(settings, new TypeReference<>() {});
        if (passwords == null || passwords.isEmpty()) {
            throw new IllegalArgumentException("Group mode requires RELAY_GROUP_USERS");
        }
        var users = new ArrayList<UserDetails>();
        for (var user : passwords.entrySet()) {
            String username = user.getKey();
            String password = user.getValue();
            if (!username.matches("[a-z][a-z0-9_-]{1,39}") || username.equals("local")
                    || password == null || password.length() < 12
                    || password.getBytes(StandardCharsets.UTF_8).length > 72) {
                throw new IllegalArgumentException("Invalid group username or password length");
            }
            users.add(User.withUsername(username).password(encoder.encode(password)).roles("MEMBER").build());
        }
        return new InMemoryUserDetailsManager(users);
    }

    @Bean
    SecurityFilterChain filterChain(HttpSecurity http, @Value("${relay.group-mode}") boolean groupMode) throws Exception {
        http.requestCache(cache -> cache.requestCache(new NullRequestCache()));
        http.exceptionHandling(errors -> errors.authenticationEntryPoint(new HttpStatusEntryPoint(HttpStatus.UNAUTHORIZED)));
        http.authorizeHttpRequests(access -> {
            access.requestMatchers("/", "/index.html", "/assets/**", "/style.css", "/app.js", "/openapi.yaml",
                    "/api/health", "/api/session", "/login", "/error").permitAll();
            if (groupMode) {
                access.anyRequest().authenticated();
            } else {
                access.anyRequest().permitAll();
            }
        });
        if (groupMode) {
            http.formLogin(login -> login.loginPage("/").loginProcessingUrl("/login")
                    .successHandler((request, response, authentication) -> response.setStatus(204))
                    .failureHandler((request, response, exception) -> response.setStatus(401)));
            http.logout(logout -> logout.logoutSuccessHandler((request, response, authentication) -> response.setStatus(204)));
        }
        return http.build();
    }
}
